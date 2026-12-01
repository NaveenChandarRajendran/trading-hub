"""
paper_trading.py - the Telegram paper desk's pure logic (ADR 0015): command parsing, strike selection, SL / target
prices, exit reasons, P&L and every message text. No Telegram, no Dhan, no I/O: telegram_desk.py feeds it data from
the paper engine. PAPER ONLY: every message that shows a trade starts with PAPER_TAG.

/entry <NIFTY|BANKNIFTY> <CE|PE> <ATM|ATM+n|ATM-n|strike> [sl <pts>] [tgt <pts>] [lots <n>]
  ATM     the listed strike nearest the spot (a tie goes to the lower strike)
  ATM+n   n listed strikes ABOVE the ATM strike, ATM-n n below (for both CE and PE: + is a higher strike)
  sl/tgt  option-premium points from the fill price; defaults sl 20, tgt 40, lots 1
"""
import math
import re
from dataclasses import dataclass

PAPER_TAG = "📝 PAPER"
SYMBOLS = ("NIFTY", "BANKNIFTY")
DEFAULT_SL, DEFAULT_TGT, DEFAULT_LOTS = 20.0, 40.0, 1
MAX_LOTS = 50
TICK = 0.05
ENTRY_FORMAT = ("Format: /entry <NIFTY|BANKNIFTY> <CE|PE> <ATM|ATM+n|ATM-n|strike> [sl <pts>] [tgt <pts>] [lots <n>]\n"
                "e.g. /entry NIFTY CE ATM sl 20 tgt 40\n"
                "     /entry BANKNIFTY PE ATM+1 sl 30 tgt 60 lots 2")


class ParseError(ValueError):
    """Bad command input: the message is shown to the user as is."""


@dataclass(frozen=True)
class Entry:
    symbol: str
    option_type: str  # CE / PE
    atm_offset: int | None  # ATM+n -> n (ATM -> 0); None when a strike is given
    strike: float | None
    sl_pts: float = DEFAULT_SL
    tgt_pts: float = DEFAULT_TGT
    lots: int = DEFAULT_LOTS


def _num(word, name, integer=False):
    try:
        v = int(word) if integer else float(word)
    except ValueError:
        raise ParseError(f"{name} must be a number, not '{word}'.\n{ENTRY_FORMAT}")
    if not math.isfinite(v) or v <= 0:
        raise ParseError(f"{name} must be above 0.\n{ENTRY_FORMAT}")
    return v


def parse_entry(args):
    """The words after /entry -> Entry. Raises ParseError with the right format."""
    words = [w.strip() for w in (args.split() if isinstance(args, str) else args) if w.strip()]
    if len(words) < 3:
        raise ParseError(f"Missing symbol, CE/PE or strike.\n{ENTRY_FORMAT}")
    symbol, opt, pick = words[0].upper(), words[1].upper(), words[2].upper()
    if symbol not in SYMBOLS:
        raise ParseError(f"Symbol must be NIFTY or BANKNIFTY, not '{words[0]}'.\n{ENTRY_FORMAT}")
    if opt not in ("CE", "PE"):
        raise ParseError(f"Option type must be CE or PE, not '{words[1]}'.\n{ENTRY_FORMAT}")
    m = re.fullmatch(r"ATM(?:([+-])(\d+))?", pick)
    if m:
        offset, strike = (int(m.group(2)) * (1 if m.group(1) == "+" else -1)) if m.group(1) else 0, None
        if abs(offset) > 20:
            raise ParseError(f"ATM offset must be within ±20 strikes.\n{ENTRY_FORMAT}")
    elif re.fullmatch(r"\d+(\.\d+)?", pick):
        offset, strike = None, float(pick)
    else:
        raise ParseError(f"Strike must be ATM, ATM+n, ATM-n or a number, not '{words[2]}'.\n{ENTRY_FORMAT}")
    opts = {"sl": DEFAULT_SL, "tgt": DEFAULT_TGT, "lots": DEFAULT_LOTS}
    rest = words[3:]
    if len(rest) % 2:
        raise ParseError(f"Each of sl / tgt / lots needs a value.\n{ENTRY_FORMAT}")
    seen = set()
    for key, value in zip(rest[::2], rest[1::2]):
        key = key.lower()
        if key not in opts:
            raise ParseError(f"Unknown option '{key}': use sl, tgt or lots.\n{ENTRY_FORMAT}")
        if key in seen:
            raise ParseError(f"'{key}' given twice.\n{ENTRY_FORMAT}")
        seen.add(key)
        opts[key] = _num(value, key, integer=key == "lots")
    if opts["lots"] > MAX_LOTS:
        raise ParseError(f"lots must be at most {MAX_LOTS}.\n{ENTRY_FORMAT}")
    return Entry(symbol, opt, offset, strike, float(opts["sl"]), float(opts["tgt"]), int(opts["lots"]))


def parse_exit(args):
    """/exit [n] -> n (the number /pnl shows) or None."""
    words = (args.split() if isinstance(args, str) else list(args)) if args else []
    if not words:
        return None
    if len(words) > 1 or not words[0].lstrip("#").isdigit() or int(words[0].lstrip("#")) < 1:
        raise ParseError("Format: /exit [n]  (n = the trade number from /pnl; leave it out when one trade is open)")
    return int(words[0].lstrip("#"))


def pick_strike(strikes, spot, entry):
    """The strike of an Entry from the listed strikes (any order) and the spot. Raises ParseError when not listed."""
    ladder = sorted(set(float(s) for s in strikes))
    if not ladder:
        raise ParseError("No strikes listed for this expiry.")
    if entry.strike is not None:
        if entry.strike not in ladder:
            near = min(ladder, key=lambda s: (abs(s - entry.strike), s))
            raise ParseError(f"Strike {entry.strike:g} is not listed. Nearest: {near:g}.")
        return entry.strike
    if not spot or spot <= 0:
        raise ParseError("No live spot price yet; try again in a few seconds.")
    atm = min(range(len(ladder)), key=lambda i: (abs(ladder[i] - spot), ladder[i]))
    i = atm + entry.atm_offset
    if not 0 <= i < len(ladder):
        raise ParseError(f"ATM{entry.atm_offset:+d} is outside the listed strikes.")
    return ladder[i]


def to_tick(price):
    """Nearest 0.05."""
    return round(round(price / TICK) * TICK, 2)


def levels(entry_price, sl_pts, tgt_pts):
    """(stop, target) premium prices from the fill price. Raises ParseError when the stop would be at or below 0."""
    stop, target = to_tick(entry_price - sl_pts), to_tick(entry_price + tgt_pts)
    if stop <= 0:
        raise ParseError(f"SL {sl_pts:g} pts is at or below 0 for a premium of {entry_price:g}: use a smaller sl.")
    return stop, target


def exit_reason(order):
    """The engine's SELL order dict that closed a trade -> SL / TARGET / EOD / MANUAL."""
    if order.get("oco_group") and order.get("order_type") == "SL-M":
        return "SL"
    if order.get("oco_group") and order.get("order_type") == "LIMIT":
        return "TARGET"
    if (order.get("reason") or "").startswith("Auto square-off"):
        return "EOD"
    return "MANUAL"


def gross_pnl(entry_price, exit_price, qty):
    """Option buying: (exit - entry) x qty, in ₹."""
    return round((exit_price - entry_price) * qty, 2)


# ---------------------------------------------------------------- messages
def inr(v, sign=False):
    v = 0.0 if v is None else float(v)
    s = f"₹{abs(v):,.2f}"
    return (("+" if v > 0 else "−" if v < 0 else "") + s) if sign else ("−" + s if v < 0 else s)


def px(v):
    return "–" if v is None else f"{v:,.2f}"


def contract(symbol, expiry, strike, option_type):
    return f"{symbol} {expiry} {strike:g} {option_type}"


def quote_line(q):
    q = q or {}
    return f"LTP {px(q.get('ltp'))} · bid {px(q.get('bid'))} / ask {px(q.get('ask'))}"


def preview_text(c, q, qty, lots, lot_size, entry, stop, target):
    return (f"{PAPER_TAG} · entry preview\n{c}\n{quote_line(q)}\n"
            f"Qty {qty} ({lots} lot{'s' if lots > 1 else ''} × {lot_size})\n"
            f"SL {px(stop)} (−{entry.sl_pts:g}) · Target {px(target)} (+{entry.tgt_pts:g})  (from LTP; final from the fill)\n"
            f"Buys at the best ask. Confirm within 60 s.")


def filled_text(n, c, q, qty, price, stop, target, protect_error=""):
    t = (f"{PAPER_TAG} · BUY #{n} filled\n{c}\nQty {qty} @ {px(price)} (best ask)\n{quote_line(q)}\n"
         f"SL {px(stop)} · Target {px(target)}  (trigger on LTP, exit at bid)")
    return t + (f"\n⚠️ SL / target not set: {protect_error}. Use /exit." if protect_error else "")


def exit_text(c, reason, qty, entry, exit_price, gross, charges, q=None):
    net = round(gross - charges, 2)
    head = {"SL": "🔴 SL hit", "TARGET": "🟢 Target hit", "EOD": "⏰ EOD square-off", "MANUAL": "Exited"}.get(reason, reason)
    return (f"{PAPER_TAG} · {head}\n{c}\nQty {qty} · entry {px(entry)} → exit {px(exit_price)} (bid)\n"
            + (f"{quote_line(q)}\n" if q else "")
            + f"Gross {inr(gross, True)} · charges {inr(charges)} · net {inr(net, True)}")


def pnl_text(open_rows, realised):
    """open_rows: [{n, contract, qty, entry, ltp, bid, ask, unrealised, stop, target}]; realised: {gross, charges, net, trades}."""
    lines = [f"{PAPER_TAG} · P&L"]
    if not open_rows:
        lines.append("No open trades.")
    for r in open_rows:
        lines.append(f"#{r['n']} {r['contract']} · qty {r['qty']} @ {px(r['entry'])}\n"
                     f"   {quote_line(r)} · P&L {inr(r['unrealised'], True)} (at LTP)\n"
                     f"   SL {px(r['stop'])} · Target {px(r['target'])}")
    lines.append(f"Today realised: gross {inr(realised['gross'], True)} · charges {inr(realised['charges'])} · "
                 f"net {inr(realised['net'], True)} ({realised['trades']} closed)")
    return "\n".join(lines)


def trades_text(rows):
    """rows: [{contract, qty, entry, exit, entryAt, exitAt, reason, gross, charges, net, open}]."""
    if not rows:
        return f"{PAPER_TAG} · today's trades\nNo trades today."
    lines = [f"{PAPER_TAG} · today's trades"]
    for r in rows:
        if r["open"]:
            lines.append(f"• {r['contract']} · qty {r['qty']} · in {r['entryAt']} @ {px(r['entry'])} · OPEN")
        else:
            lines.append(f"• {r['contract']} · qty {r['qty']} · {r['entryAt']} @ {px(r['entry'])} → {r['exitAt']} @ "
                         f"{px(r['exit'])} · {r['reason']} · net {inr(r['net'], True)} (gross {inr(r['gross'], True)}, "
                         f"charges {inr(r['charges'])})")
    return "\n".join(lines)


def summary(rows):
    """Closed round trips -> {trades, wins, losses, gross, charges, net}."""
    closed = [r for r in rows if not r["open"]]
    return {"trades": len(closed), "wins": sum(r["net"] > 0 for r in closed), "losses": sum(r["net"] <= 0 for r in closed),
            "gross": round(sum(r["gross"] for r in closed), 2), "charges": round(sum(r["charges"] for r in closed), 2),
            "net": round(sum(r["net"] for r in closed), 2)}


def summary_text(day, s):
    if not s["trades"]:
        return f"{PAPER_TAG} · day summary {day}\nNo trades today."
    return (f"{PAPER_TAG} · day summary {day}\nTrades {s['trades']} · wins {s['wins']} · losses {s['losses']}\n"
            f"Gross {inr(s['gross'], True)} · charges {inr(s['charges'])} · net {inr(s['net'], True)}")


HELP = (f"{PAPER_TAG} trading bot: simulated trades only, never real orders.\n\n"
        "/entry <NIFTY|BANKNIFTY> <CE|PE> <ATM|ATM+n|ATM-n|strike> [sl <pts>] [tgt <pts>] [lots <n>]\n"
        "   /entry NIFTY CE ATM sl 20 tgt 40\n"
        "   /entry BANKNIFTY PE ATM+1 sl 30 tgt 60 lots 2\n"
        "   /entry NIFTY PE 24000\n"
        "   Nearest expiry. ATM+1 = one strike higher. sl / tgt in premium points (default 20 / 40, 1 lot).\n"
        "   Buys at the best ask after you Confirm; SL / target trigger on LTP and exit at the bid.\n"
        "/exit [n]  close trade n from /pnl (or the only open one) at the bid\n"
        "/exitall   close every open trade\n"
        "/pnl       open trades with live P&L + today's realised\n"
        "/trades    today's trades\n"
        "/help      this list\n\n"
        "Entries 09:15–15:20 IST on trading days; open trades square off at 15:20; summary at 15:31.")
