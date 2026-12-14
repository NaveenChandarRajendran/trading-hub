"""
algo_alerts.py - what the Telegram bot says about the PAPER algos (ADR 0018), and the one end-of-day summary.

  * Entry / add / partial exit / exit of every paper algo, as it happens. The hook is AlgoBroker.listeners: every
    paper algo (OI Breakout, Trending OI, ORB, ORB Quick) trades through an AlgoBroker, so one hook covers them all,
    including the engine's own square-off. A fill is queued and sent a couple of seconds later, so the algo has
    stored its target / stop for the entry message.
  * The day summary at 15:31: every algo + the manual "Telegram" strategy (bot and app trades), from the paper store
    (the same records as the Strategies P&L diary), and the month's net so far.

Read-only: nothing here places, changes or cancels an order. PAPER ONLY, never real orders.
"""
import logging
import threading
from datetime import date, timedelta

from paper_trading import PAPER_TAG, exit_reason, inr, px
from scalper_reports import round_trips

log = logging.getLogger("algo_alerts")

SETTLE = 2.0  # seconds between a fill and its message (the algo finishes recording the trade first)
TOI_PREFIX = "Trending OI "  # trending_oi_algo's order tags: "Trending OI <reason>"


def contract_of(inst, security_id):
    """NIFTY 26050 CE (short; the expiry is the nearest one the algos trade)."""
    inst = inst or {}
    if inst.get("strike") is not None:
        return f"{inst.get('symbol', '')} {float(inst['strike']):g} {inst.get('optionType', '')}".strip()
    return inst.get("name") or str(security_id)


def reason_of(setup):
    """An algo's exit order tag -> its reason: "ORB Quick breakout exit: target" -> "target",
    "Square-off 15:25" -> "Square-off 15:25", "Trending OI stop hit" -> "stop hit"."""
    s = (setup or "").strip()
    if "exit:" in s:
        return s.rsplit("exit:", 1)[1].strip()
    if s.startswith(TOI_PREFIX):
        return s[len(TOI_PREFIX):].strip()
    return s


def order_reason(order, setup=None):
    """The exit reason of an algo's SELL order: its tag, or the engine's own square-off (made inside a price tick, so
    untagged: its reason is "Auto square-off HH:MM")."""
    setup = order.get("setup", "") if setup is None else setup
    if not (setup or "").strip() and (order.get("reason") or "").startswith("Auto square-off"):
        return "Square-off " + order["reason"][-5:]
    return reason_of(setup)


def is_square_off(reason):
    r = (reason or "").strip().lower()
    return r.startswith("square-off") or (len(r) == 5 and r[2] == ":" and r.replace(":", "").isdigit())


def reason_label(reason):
    """Short header label: TARGET / STOP / 15:25 SQUARE-OFF; "" when the reason is a sentence (shown as Why: instead)."""
    r = (reason or "").strip()
    if is_square_off(r):
        hhmm = r[-5:] if r[-5:].replace(":", "").isdigit() else ""
        return f"{hhmm} SQUARE-OFF".strip()
    return r.upper() if r and len(r) <= 20 else ""


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _open_trades(service):
    """The algo's open trade(s): ORB {setups: {k: {open}}}, ORB Quick / Trending OI {open}, OI Breakout states[index]."""
    st = getattr(service, "state", None)
    if isinstance(st, dict):
        if isinstance(st.get("setups"), dict):
            return [s.get("open") for s in st["setups"].values() if isinstance(s, dict)]
        return [st.get("open")]
    sts = getattr(service, "states", None)
    if isinstance(sts, dict):
        return [s.get("open") for s in sts.values() if isinstance(s, dict)]
    return []


def _closed_trades(service):
    st = getattr(service, "state", None)
    if isinstance(st, dict):
        return [t for t in st.get("closed") or [] if isinstance(t, dict)]
    sts = getattr(service, "states", None)
    if isinstance(sts, dict):
        return [t for s in sts.values() if isinstance(s, dict) for t in s.get("closed") or [] if isinstance(t, dict)]
    return []


def tells_reason(setup):
    """True when an exit order's tag carries its reason (ORB / ORB Quick "... exit: <reason>", Trending OI, square-off).
    The OI Breakout's exit keeps its entry's tag: its reason comes from the algo's closed trade (closed_reason)."""
    s = (setup or "").strip()
    return "exit:" in s or s.startswith(TOI_PREFIX) or is_square_off(s)


def closed_reason(service, security_id, exit_hm=""):
    """exitReason of the algo's closed trade in security_id (the one closed at exit_hm "HH:MM" if given), or ""."""
    try:
        mine = [t for t in _closed_trades(service) if t.get("securityId") == security_id]
    except Exception:
        return ""
    hit = [t for t in mine if exit_hm and str(t.get("exitAt", "")).startswith(exit_hm)] or mine
    return str(hit[-1].get("exitReason") or "") if hit else ""


def entry_lines(service, security_id, symbol="NIFTY"):
    """Target / stop / why of the algo's open trade in security_id (whatever that algo stores). [] if unknown."""
    o = next((o for o in _open_trades(service) if isinstance(o, dict) and o.get("securityId") == security_id), None)
    if not o:
        return []
    out = []
    if "targetPts" in o and _num(o.get("target")) and _num(o.get("stop")):  # ORB Quick: premium levels
        out.append(f"Target ₹{px(o['target'])} · SL ₹{px(o['stop'])}")
    elif _num(o.get("stopPct")) and _num(o.get("targetPct")):  # OI Breakout: premium % + spot levels
        out.append(f"Premium target +{o['targetPct']:g}% · SL −{o['stopPct']:g}%")
    stop = o.get("stop")
    if isinstance(stop, dict) and _num(stop.get("price")):  # OI Breakout / Trending OI: an index close beyond a level
        out.append(f"Stop: {symbol} close {stop.get('dir', '')} {stop['price']:,.2f}".replace("  ", " "))
    elif _num(stop) and o.get("dir") in ("long", "short"):  # ORB Algo: an index close beyond the stop
        out.append(f"Stop: {symbol} close {'below' if o['dir'] == 'long' else 'above'} {stop:,.2f}")
    targets = o.get("targets")
    if isinstance(targets, list) and targets:
        out.append("Targets: " + " / ".join(f"{t[0]} {t[1]:,.2f}" for t in targets if isinstance(t, (list, tuple)) and len(t) == 2))
    if _num(o.get("target")) and "targetPts" not in o:
        out.append(f"{symbol} target {o['target']:,.2f}")
    why = o.get("reason")
    if isinstance(why, str) and why:
        out.append(f"Why: {why}")
    elif o.get("name") and _num(o.get("entrySpot")):
        out.append(f"{o['name']} · {symbol} {o['entrySpot']:,.2f}")
    return out


def _hm(t):
    return t.strftime("%H:%M") if hasattr(t, "strftime") else str(t)[11:16]


# ---------------------------------------------------------------- live messages
def entry_text(algo, at, contract, lots, qty, price, lines=()):
    return "\n".join([f"{PAPER_TAG} · 🟢 {algo} ENTRY · {_hm(at)}",
                      f"{contract} · {lots} lot{'s' if lots != 1 else ''} ({qty} qty) @ ₹{px(price)}", *lines])


def add_text(algo, at, contract, lots, qty, price, open_qty):
    return (f"{PAPER_TAG} · ➕ {algo} ADD · {_hm(at)}\n"
            f"{contract} · +{lots} lot{'s' if lots != 1 else ''} ({qty} qty) @ ₹{px(price)} · now {open_qty} qty")


def partial_text(algo, at, contract, qty, price, booked, open_qty, reason=""):
    return (f"{PAPER_TAG} · 🟡 {algo} PARTIAL EXIT · {_hm(at)}\n"
            f"{contract} · {qty} qty sold @ ₹{px(price)}" + (f" ({reason})" if reason else "") + "\n"
            f"Booked {inr(booked, True)} before charges · {open_qty} qty still open")


def exit_text(algo, at, contract, trip, reason, day_net, day_trades):
    label = reason_label(reason)
    icon = "⏹" if is_square_off(reason) else ("✅" if trip["net"] > 0 else "❌")
    lines = [f"{PAPER_TAG} · {icon} {algo} EXIT · {_hm(at)}" + (f" · {label}" if label else ""),
             f"{contract} · {trip['qty']} qty · ₹{px(trip['avgBuy'])} → ₹{px(trip['avgSell'])}",
             f"Net {inr(trip['net'], True)} (gross {inr(trip['pnl'], True)} · charges {inr(trip['charges'])})"]
    if reason and not label:
        lines.append(f"Why: {reason}")
    lines.append(f"{algo} today: {inr(day_net, True)} · {day_trades} trade{'s' if day_trades != 1 else ''}")
    return "\n".join(lines)


class AlgoAlerts:
    """algos: [{"name": "ORB Quick", "service": <algo service>, "mode": "paper"}]. Hooks every paper algo's broker;
    flush() (the Telegram desk's timer) sends what is due. send(text) posts to the allowed chat."""

    def __init__(self, algos, send, clock):
        self.send, self.clock = send, clock
        self._queue, self._seen, self._lock = [], set(), threading.Lock()
        for a in algos:
            broker = getattr(a.get("service"), "broker", None)
            if broker is not None and a.get("mode") == "paper" and hasattr(broker, "listeners"):
                broker.listeners.append(lambda b, order, setup, a=a: self.on_fill(a, b, order, setup))
            if a.get("mode") == "paper" and isinstance(getattr(a.get("service"), "alert_listeners", None), list):
                a["service"].alert_listeners.append(lambda _name, text: self.send(f"{PAPER_TAG} · {text}"))

    def on_fill(self, algo, broker, order, setup):
        """Called by AlgoBroker for every FILLED order (on the algo's thread): note what the engine says now."""
        if order.get("status") != "FILLED":
            return
        key = (algo["name"], str(broker.day), order.get("id"))
        sid = order["security_id"]
        with self._lock:
            if key in self._seen:
                return
            self._seen.add(key)
        e = broker.engine
        pos = e.positions.get(sid)
        open_qty = pos.open_qty if pos else 0
        qty = int(order.get("qty") or 0)
        price = float(order.get("avg_price") or 0)
        item = {"algo": algo, "broker": broker, "sid": sid, "side": order["side"], "qty": qty, "lots": order.get("lots"),
                "reason": order_reason(order, setup), "tagged": tells_reason(order_reason(order, setup)) or tells_reason(setup),
                "price": price, "setup": setup, "at": self.clock(), "open_qty": open_qty,
                "contract": contract_of(broker.instruments.get(sid), sid)}
        if order["side"] == "BUY":
            item["kind"] = "add" if open_qty > qty else "entry"
        elif open_qty > 0:
            item.update(kind="partial", booked=round((price - (pos.avg_buy if pos else price)) * qty, 2))
        else:
            closed, _ = round_trips([t.to_dict() for t in e.trades if t.security_id == sid])
            if not closed:
                return
            item.update(kind="exit", trip=closed[-1])
        with self._lock:
            self._queue.append(item)

    def flush(self, now=None):
        now = now or self.clock()
        with self._lock:
            due = [i for i in self._queue if (now - i["at"]).total_seconds() >= SETTLE]
            self._queue = [i for i in self._queue if i not in due]
        for i in due:
            try:
                self.send(self.text(i))
            except Exception:
                log.exception("algo alert not sent")

    def text(self, i):
        name, at = i["algo"]["name"], i["at"]
        symbol = i["contract"].split(" ")[0] if i["contract"] else "NIFTY"
        if i["kind"] == "entry":
            try:
                lines = entry_lines(i["algo"]["service"], i["sid"], symbol)
            except Exception:
                lines = []
            return entry_text(name, at, i["contract"], i["lots"], i["qty"], i["price"], lines)
        if i["kind"] == "add":
            return add_text(name, at, i["contract"], i["lots"], i["qty"], i["price"], i["open_qty"])
        reason = i["reason"]
        if not i["tagged"]:  # the OI Breakout: the reason is in its closed trade
            reason = closed_reason(i["algo"]["service"], i["sid"], _hm(at)) or reason
        if i["kind"] == "partial":
            return partial_text(name, at, i["contract"], i["qty"], i["price"], i["booked"], i["open_qty"], reason)
        closed, _ = round_trips([t.to_dict() for t in i["broker"].engine.trades])
        return exit_text(name, at, i["contract"], i["trip"], reason, round(sum(t["net"] for t in closed), 2), len(closed))


# ---------------------------------------------------------------- the day summary (15:31)
def _trips(store, acc, day, name_of):
    """Closed round trips of one account on day, each with its exit order and its entry order."""
    fills = store.trades_between(acc, day, day)
    orders = {o["id"]: o for o in store.orders(acc, day)}
    closed, still_open = round_trips([{**f, "name": name_of(f["security_id"])} for f in fills])
    out = []
    for t in closed:
        mine = [f for f in fills if f["security_id"] == t["securityId"] and t["entryAt"] <= f["time"] <= t["exitAt"]]
        buys, sells = [f for f in mine if f["side"] == "BUY"], [f for f in mine if f["side"] != "BUY"]
        out.append({**t, "entryOrder": orders.get(buys[0]["order_id"], {}) if buys else {},
                    "exitOrder": orders.get(sells[-1]["order_id"], {}) if sells else {}})
    return out, still_open


MANUAL_REASON = {"SL": "SL", "TARGET": "target", "EOD": "15:20 square-off", "MANUAL": "exit"}


def group_report(store, accounts, day, name_of, manual=False, service=None):
    """{trades, wins, losses, gross, charges, net, lines, open} of a strategy's accounts on day. service: the running
    algo, for exit reasons its order tags don't carry (closed_reason)."""
    trips, still = [], []
    for acc in accounts:
        c, o = _trips(store, acc, day, name_of)
        trips += c
        still += o
    trips.sort(key=lambda t: t["entryAt"])
    lines = []
    for t in trips:
        if manual:
            why = MANUAL_REASON.get(exit_reason(t["exitOrder"]), "exit")
            src = "bot" if t["entryOrder"].get("source") == "telegram" else "app"
            lines.append(f"   {t['name']} {inr(t['net'], True)} ({why}) · {src}")
        else:
            why = order_reason(t["exitOrder"])
            if not (tells_reason(t["exitOrder"].get("setup")) or is_square_off(why)) and service is not None:
                why = closed_reason(service, t["securityId"], (t["exitAt"] or "")[11:16]) or why
            if is_square_off(why):
                why = reason_label(why).lower()
            lines.append(f"   {t['name']} {inr(t['net'], True)}" + (f" ({why})" if why else ""))
    lines += [f"   {t['name']} still open" for t in still]
    gross = round(sum(t["pnl"] for t in trips), 2)
    charges = round(sum(t["charges"] for t in trips), 2)
    return {"trades": len(trips), "wins": sum(t["net"] > 0 for t in trips), "losses": sum(t["net"] <= 0 for t in trips),
            "gross": gross, "charges": charges, "net": round(gross - charges, 2), "lines": lines, "open": len(still)}


def month_net(store, accounts, day):
    """Net (realised - charges) of the accounts from the 1st of day's month to day."""
    first = day[:8] + "01"
    return round(sum(r["realized"] - r["charges"] for acc in accounts for r in store.day_summary(acc, first, day)), 2)


def trading_days(day, is_trading_day):
    d, end, n = date.fromisoformat(day[:8] + "01"), date.fromisoformat(day), 0
    while d <= end:
        n += bool(is_trading_day(d))
        d += timedelta(days=1)
    return n


OFF, SIGNALS = "off", "signals"


def _block(title, r):
    if r == OFF:
        return [f"⏸ {title}   off today"]
    if r == SIGNALS:
        return [f"📡 {title}   signals only (no paper trades)"]
    if not r["trades"] and not r["open"]:
        return [f"➖ {title}   no trades"]
    icon = "✅" if r["net"] > 0 else "❌" if r["net"] < 0 else "➖"
    wl = " · ".join(x for x in (f"won {r['wins']}" if r["wins"] else "", f"lost {r['losses']}" if r["losses"] else "") if x)
    head = f"{icon} {title}   {inr(r['net'], True)}"
    return [head, f"   {r['trades']} trade{'s' if r['trades'] != 1 else ''}" + (f" · {wl}" if wl else ""), *r["lines"]]


def summary_text(day, algo_reports, manual_report, mtd_net, mtd_days):
    """algo_reports: [(name, report | OFF | SIGNALS)]; manual_report: the Telegram strategy's."""
    reports = [r for _, r in algo_reports if isinstance(r, dict)] + [manual_report]
    trades = sum(r["trades"] for r in reports)
    wins, losses = sum(r["wins"] for r in reports), sum(r["losses"] for r in reports)
    gross, charges = round(sum(r["gross"] for r in reports), 2), round(sum(r["charges"] for r in reports), 2)
    net = round(gross - charges, 2)
    d = date.fromisoformat(day)
    out = [f"{PAPER_TAG} · Day summary · {d:%a %d %b %Y}", ""]
    if trades:
        out += [f"TOTAL   net {inr(net, True)}", f"Trades {trades} · won {wins} · lost {losses}",
                f"Gross {inr(gross, True)} · charges {inr(charges)}"]
    else:
        out.append("TOTAL   no trades today")
    out += ["", "── Algos ──"]
    for name, r in algo_reports:
        out += _block(name, r)
    out += ["", "── Manual (Telegram strategy) ──", *_block("Manual", manual_report), ""]
    out.append(f"Month to date: net {inr(mtd_net, True)} ({mtd_days} trading day{'s' if mtd_days != 1 else ''})")
    return "\n".join(out)


def day_summary(store, day, algos, manual_accounts, name_of, is_trading_day):
    """The 15:31 message. algos: [{"name", "account" (pt_accounts name), "mode"}]; manual_accounts: the Telegram
    strategy's account ids (every capital period)."""
    accounts = store.accounts()
    reports, all_accs = [], list(manual_accounts)
    for a in algos:
        accs = [x["id"] for x in accounts if x.get("name") == a["account"]]
        all_accs += accs
        r = OFF if a.get("mode") == "off" else group_report(store, accs, day, name_of, service=a.get("service"))
        if a.get("mode") == "signals" and not r["trades"]:
            r = SIGNALS
        reports.append((a["name"], r))
    manual = group_report(store, manual_accounts, day, name_of, manual=True)
    return summary_text(day, reports, manual, month_net(store, all_accs, day), trading_days(day, is_trading_day))
