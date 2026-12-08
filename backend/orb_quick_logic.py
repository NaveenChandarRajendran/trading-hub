"""
orb_quick_logic.py - ORB Quick's rules (docs/strategies/orb-quick.md), pure: no I/O, no clock, no orders. PAPER ONLY.

orb_quick_service.py feeds it closed NIFTY 1-minute candles (on_minute), the open option's ticks (on_tick) and the
15:25 time (square_off); it returns events (the decision log) and actions (enter / exit), which the service turns into
paper orders and answers with on_filled / on_entry_failed / on_exited / on_exit_failed.

One opening range (OR, orMinutes = 15: 09:15-09:29, locked by the 09:29 candle; 09:30 is the first signal candle).
  breakout   the first close >= OR high + breakoutBufferPts (5 spot pts) -> buy CE (<= OR low - buffer -> buy PE);
             a close beyond the level by less, or a wick only, is not a breakout (logged, keep waiting)
  reversal   only after the breakout's STOP: the first candle closing back inside the OR by at least the buffer
             (after a CE: OR low <= close <= OR high - buffer; after a PE: OR low + buffer <= close <= OR high; the
             candle during which the stop hit counts) -> buy the opposite side
Exits on the option premium, every tick: target = entry + targetPts, stop = entry - stopPts. At squareOff (15:25)
everything is sold. At most maxTrades (2) a day; a target, 15:25 or kill-switch exit of the breakout ends the day.

state (JSON, saved after every change):
  day, dayOpen, lastMinute (epoch start of the newest candle evaluated), trades, halted (kill switch),
  or {minutes, high, low, done},
  slots {breakout | reversal: {key, name, status: waiting | armed | in trade | done | skipped | off, reason}},
  stoppedAt (epoch of the breakout's stop: the reversal's candle must close after it), firstSide (CE | PE),
  open: trade | None, closed [trade]
  trade: {trade, name, side, strike, securityId, option, lots, qty, entryAt, entrySpot, entryPrice, target, stop, best,
          exitAt, exitSpot, exitPrice, exitReason (target | stop | 15:25 | kill switch | ...), exitWhy, premiumPts,
          points (spot: CE exit - entry, PE entry - exit), pnl (gross), charges, net}
"""
from datetime import datetime, timedelta

from orb_quick_config import TRADES
from store import IST

OPEN_MIN = 9 * 60 + 15


def fmt(x):
    if x is None:
        return "–"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def event(kind, message, trade="", side=None):
    return {"type": "event", "kind": kind, "message": message, "data": {"setup": trade, "side": side}}


def action(do, **kw):
    return {"type": "action", "do": do, **kw}


def cap(text):
    """A log line starts with a capital: "the 09:31 candle ..." -> "The 09:31 candle ..."."""
    return text[:1].upper() + text[1:]


def lots_text(n):
    return f"{n} lot{'s' if n != 1 else ''}"


def new_state(day, s):
    n = s["orMinutes"]
    end = OPEN_MIN + n - 1
    return {"day": day, "dayOpen": None, "lastMinute": 0, "trades": 0, "halted": False,
            "or": {"minutes": n, "high": None, "low": None, "done": False},
            "slots": {"breakout": {"key": "breakout", "name": TRADES["breakout"], "status": "waiting",
                                   "reason": f"{n}-minute OR forming (09:15–{end // 60:02d}:{end % 60:02d})"},
                      "reversal": {"key": "reversal", "name": TRADES["reversal"], "status": "waiting",
                                   "reason": "only after the breakout's stop"}},
            "stoppedAt": None, "firstSide": None, "open": None, "closed": []}


def minute_of(epoch_start):
    """Minutes since 09:15 of a candle start, and its IST datetime."""
    t = datetime.fromtimestamp(epoch_start, IST)
    return t.hour * 60 + t.minute - OPEN_MIN, t


def strike_for(strikes, spot, side, offset):
    """(ATM, the strike `offset` strikes in the money: CE below ATM, PE above) or (ATM, None) off the list.
    ATM = the strike nearest spot (a tie goes to the lower strike)."""
    ks = sorted({float(k) for k in strikes})  # each strike once (a list of CE and PE legs names it twice)
    if not ks:
        return None, None
    atm = min(ks, key=lambda k: (abs(k - spot), k))
    j = ks.index(atm) + (-offset if side == "CE" else offset)
    return atm, (ks[j] if 0 <= j < len(ks) else None)


def opposite(side):
    return "PE" if side == "CE" else "CE"


def _end_day(state, why, out=None, kind="info"):
    """Every slot that can still trade is done for the day."""
    for sl in state["slots"].values():
        if sl["status"] in ("waiting", "armed"):
            sl["status"], sl["reason"] = "done", why
    if out is not None:
        out.append(event(kind, f"Done for the day: {why}"))


# ---------------------------------------------------------------- candles
def on_minute(state, c, s, ctx):
    """A closed 1-minute NIFTY candle {time (start, epoch), open, high, low, close}.
    ctx: {live: entries allowed (False while catching up), stale, dayPnl, capital}. Returns events and actions."""
    out = []
    mins, start = minute_of(c["time"])
    if mins < 0 or c["time"] <= state.get("lastMinute", 0):
        return out
    state["lastMinute"] = c["time"]
    if state["dayOpen"] is None:
        state["dayOpen"] = c["open"]
        out.append(event("info", f"Day's open {fmt(c['open'])} (the {start:%H:%M} candle)"))
    o = state["or"]
    if not o["done"]:
        o["minutes"] = n = s["orMinutes"]  # a Settings change applies while the OR is still forming
        if mins < n:
            o["high"] = c["high"] if o["high"] is None else max(o["high"], c["high"])
            o["low"] = c["low"] if o["low"] is None else min(o["low"], c["low"])
        if mins >= n - 1 and o["high"] is not None:
            o["done"] = True
            out.append(event("or", f"{n}m OR locked with the {start:%H:%M} candle: high {fmt(o['high'])}, low {fmt(o['low'])}, "
                                   f"size {fmt(o['high'] - o['low'])} pts"))
            b = state["slots"]["breakout"]
            if b["status"] == "waiting":
                b["status"], b["reason"] = "armed", armed_text(o, s["breakoutBufferPts"])
                out.append(event("signal", f"Armed: {b['reason']}", "breakout"))
    if not o["done"] or mins < o["minutes"]:  # the candle that locks the OR is not a signal candle
        return out
    close, hm, hi, lo = c["close"], start.strftime("%H:%M"), o["high"], o["low"]
    buf = s["breakoutBufferPts"]  # read on every candle: a Settings change applies to the next decision
    b, r = state["slots"]["breakout"], state["slots"]["reversal"]
    if b["status"] == "armed" and state["open"] is None:
        b["reason"] = armed_text(o, buf)
        if close >= hi + buf or close <= lo - buf:
            side = "CE" if close >= hi + buf else "PE"
            why = (f"the {hm} candle closed {fmt(close)} ≥ OR high {fmt(hi)} + {fmt(buf)}" if side == "CE" else
                   f"the {hm} candle closed {fmt(close)} ≤ OR low {fmt(lo)} − {fmt(buf)}")
            out += _enter(state, "breakout", side, why, c, start, s, ctx)
        elif close > hi:
            out.append(event("info", f"Not a breakout: the {hm} candle closed {fmt(close)}, only {fmt(close - hi)} pts above "
                                     f"OR high {fmt(hi)}, need {fmt(buf)}; waiting", "breakout"))
        elif close < lo:
            out.append(event("info", f"Not a breakout: the {hm} candle closed {fmt(close)}, only {fmt(lo - close)} pts below "
                                     f"OR low {fmt(lo)}, need {fmt(buf)}; waiting", "breakout"))
        elif c["high"] > hi or c["low"] < lo:
            up = c["high"] > hi
            out.append(event("info", f"Not a breakout: the {hm} candle's {'high' if up else 'low'} {fmt(c['high'] if up else c['low'])} "
                                     f"went {'above OR high' if up else 'below OR low'} {fmt(hi if up else lo)} by its wick only, "
                                     f"closed {fmt(close)} inside; waiting", "breakout"))
    elif r["status"] == "armed" and state["open"] is None:
        end_epoch = c["time"] + 60
        if state.get("stoppedAt") is not None and end_epoch <= state["stoppedAt"]:
            return out  # closed before the breakout's stop: not the reversal candle
        first = state["firstSide"]
        # back inside the OR by at least the buffer: after a CE, lo <= close <= hi - buf; after a PE, lo + buf <= close <= hi
        inside = lo <= close <= hi - buf if first == "CE" else lo + buf <= close <= hi
        if inside:
            side = opposite(first)
            why = (f"the {hm} candle closed {fmt(close)} ≤ OR high {fmt(hi)} − {fmt(buf)}, back inside after the breakout's stop"
                   if first == "CE" else
                   f"the {hm} candle closed {fmt(close)} ≥ OR low {fmt(lo)} + {fmt(buf)}, back inside after the breakout's stop")
            out += _enter(state, "reversal", side, why, c, start, s, ctx)
        elif lo <= close <= hi:
            depth = hi - close if first == "CE" else close - lo
            out.append(event("info", f"Not a reversal: the {hm} candle closed {fmt(close)}, only {fmt(depth)} pts back inside "
                                     f"{'below OR high' if first == 'CE' else 'above OR low'} {fmt(hi if first == 'CE' else lo)}, "
                                     f"need {fmt(buf)}; waiting", "reversal"))
    return out


def armed_text(o, buf):
    return (f"watching for a close ≥ {fmt(o['high'] + buf)} (OR high {fmt(o['high'])} + {fmt(buf)}) → CE, "
            f"or ≤ {fmt(o['low'] - buf)} (OR low {fmt(o['low'])} − {fmt(buf)}) → PE")


def _enter(state, key, side, why, c, start, s, ctx):
    sl = state["slots"][key]
    hm = start.strftime("%H:%M")
    loss_cap = ctx.get("capital", 0) * s["dayLossStopPct"] / 100
    skip = None
    if state["trades"] >= s["maxTrades"]:
        skip = f"skipped: the {s['maxTrades']}-trade limit for the day is reached"
    elif not ctx.get("live", True):
        skip = f"missed: the algo was not running at {hm} (caught up from history, not traded)"
    elif state.get("halted"):
        skip = "skipped: stopped by the kill switch"
    elif ctx.get("stale"):
        skip = "skipped: the live feed is stale"
    elif loss_cap and (ctx.get("dayPnl") or 0) <= -loss_cap:
        skip = f"skipped: day loss {fmt(ctx.get('dayPnl'))} reached {s['dayLossStopPct']:g}% of capital"
    if skip:
        sl["status"], sl["reason"] = "skipped", f"{why}; {skip}"
        out = [event("skip", cap(f"{why} -> buy {side}; {skip}"), key, side)]
        _end_day(state, f"the {sl['name'].lower()} was not taken", out)
        return out
    end = start + timedelta(minutes=1)
    sl["status"], sl["reason"] = "in trade", why
    if key == "breakout":
        state["firstSide"] = side
    state["open"] = {"trade": key, "name": sl["name"], "side": side, "lots": s["lots"], "pending": True,
                     "entryAt": end.strftime("%H:%M"), "entrySpot": c["close"], "targetPts": s["targetPts"], "stopPts": s["stopPts"]}
    state["trades"] += 1
    off = s["strikeOffset"]
    return [event("entry", cap(f"{why} → buy {side} at the next candle: {lots_text(s['lots'])} ({f'{off} ITM' if off else 'ATM'}); "
                               f"target premium +{fmt(s['targetPts'])}, stop −{fmt(s['stopPts'])}"), key, side),
            action("enter", trade=key, side=side, lots=s["lots"], spot=c["close"], offset=off)]


# ---------------------------------------------------------------- the open option's ticks
def on_tick(state, ltp, now):
    """A tick of the open trade's option. Target / stop on the premium LTP. Returns events and actions (empty when
    nothing happened); the best premium so far is updated in the state."""
    o = state.get("open")
    if not o or o.get("pending") or o.get("exiting") or ltp is None or o.get("entryPrice") is None:
        return []
    if ltp > (o.get("best") or 0):
        o["best"] = ltp
    hit = "target" if ltp >= o["target"] else "stop" if ltp <= o["stop"] else None
    if not hit:
        return []
    o["exiting"] = True
    why = (f"premium {fmt(ltp)} reached the target {fmt(o['target'])} (entry {fmt(o['entryPrice'])} +{fmt(o['targetPts'])})"
           if hit == "target" else
           f"premium {fmt(ltp)} fell to the stop {fmt(o['stop'])} (entry {fmt(o['entryPrice'])} −{fmt(o['stopPts'])})")
    return [event("exit", f"{'Target' if hit == 'target' else 'Stop'} at {now:%H:%M:%S}: {why}; sell {o['side']}",
                  o["trade"], o["side"]),
            action("exit", reason=hit, why=why)]


# ---------------------------------------------------------------- answers from the service (orders)
def on_filled(state, strike, security_id, price, qty, option, note=""):
    o = state["open"]
    o.pop("pending", None)
    o.update(strike=strike, securityId=security_id, option=option, entryPrice=price, qty=qty, best=price,
             target=round(price + o["targetPts"], 2), stop=round(price - o["stopPts"], 2))
    return [event("info", f"Bought {lots_text(o['lots'])} ({qty} qty) {option} @ {fmt(price)}; target {fmt(o['target'])}, "
                          f"stop {fmt(o['stop'])}" + (f" ({note})" if note else ""), o["trade"], o["side"])]


def on_entry_failed(state, why):
    o = state["open"] or {}
    key, side = o.get("trade", "breakout"), o.get("side")
    sl = state["slots"][key]
    state["open"] = None
    sl["status"], sl["reason"] = "skipped", f"entry not placed: {why}"
    state["trades"] = max(0, state["trades"] - 1)
    out = [event("skip", f"Entry not placed: {why}", key, side)]
    _end_day(state, f"the {sl['name'].lower()} was not taken", out)
    return out


def spot_points(o, exit_spot):
    if exit_spot is None or o.get("entrySpot") is None:
        return None
    return round((exit_spot - o["entrySpot"]) * (1 if o["side"] == "CE" else -1), 2) + 0.0


def on_exited(state, exit_spot, price, pnl, charges, now, reason, why, s):
    """The open trade is sold. reason: target | stop | 15:25 | kill switch | ... A breakout stop arms the reversal."""
    o = state["open"]
    key = o["trade"]
    premium_pts = round(price - o["entryPrice"], 2) if price is not None and o.get("entryPrice") is not None else None
    trade = {**{x: v for x, v in o.items() if x not in ("exiting", "pending")}, "exitAt": now.strftime("%H:%M"),
             "exitSpot": exit_spot, "exitPrice": price, "exitReason": reason, "exitWhy": why, "premiumPts": premium_pts,
             "points": spot_points(o, exit_spot), "pnl": pnl, "charges": charges,
             "net": round(pnl - (charges or 0), 2) if pnl is not None else None}
    state["closed"].append(trade)
    state["open"] = None
    sl = state["slots"][key]
    sl["status"], sl["reason"] = "done", f"closed: {reason}"
    pts = trade["points"]
    out = [event("info", f"Sold {o['side']} @ {fmt(price)} ({fmt(premium_pts) if premium_pts is not None else '–'} premium pts), "
                         f"spot {fmt(exit_spot)} ({'–' if pts is None else f'{pts:+.2f}'} pts), P&L {fmt(pnl)}, net {fmt(trade['net'])}. "
                         f"Why: {reason}", key, o["side"])]
    r = state["slots"]["reversal"]
    if key == "breakout" and reason == "stop" and s["maxTrades"] >= 2 and r["status"] == "waiting":
        state["stoppedAt"] = int(now.timestamp())
        o_ = state["or"]
        r["status"] = "armed"
        buf = s["breakoutBufferPts"]
        r["reason"] = (f"the breakout's stop hit at {now:%H:%M:%S}; waiting for a close back inside by {fmt(buf)}: "
                       + (f"≤ {fmt(o_['high'] - buf)} (OR high {fmt(o_['high'])} − {fmt(buf)})" if o["side"] == "CE" else
                          f"≥ {fmt(o_['low'] + buf)} (OR low {fmt(o_['low'])} + {fmt(buf)})")
                       + f" → buy {opposite(o['side'])}")
        out.append(event("signal", f"Armed: {r['reason']}", "reversal", opposite(o["side"])))
    elif key == "breakout" and reason == "stop":
        _end_day(state, f"max {s['maxTrades']} trade a day", out)
    elif key == "breakout":
        _end_day(state, "the breakout hit its target" if reason == "target" else f"the breakout closed ({reason})", out)
    else:
        _end_day(state, "the reversal closed", out)
    return out


def on_exit_failed(state, why):
    o = state["open"]
    if o:
        o.pop("exiting", None)
    return [event("error", f"Exit not filled ({why}); retrying on the next tick", (o or {}).get("trade", ""), (o or {}).get("side"))]


def square_off(state, spot, now, s):
    """At squareOff: sell the open trade (one still being entered is left to the entry answer); nothing new after."""
    out = []
    o = state.get("open")
    if o and not o.get("exiting") and not o.get("pending"):
        o["exiting"] = True
        out += [event("exit", f"{s['squareOff']} exit: sell {o['side']}", o["trade"], o["side"]),
                action("exit", reason=s["squareOff"], why=f"{s['squareOff']} square-off")]
    if any(sl["status"] in ("waiting", "armed") for sl in state["slots"].values()):
        _end_day(state, f"no signal before {s['squareOff']}", out)
    return out


# ---------------------------------------------------------------- replay (orb_quick_replay.py): the same rules over history
def replay_day(candles, s, option_candles, strikes, lot_size, expiry=""):
    """The rules over one day of NIFTY 1-minute candles (Dhan history), with the options' 1-minute candles for the
    premium. Same functions as live (on_minute, on_filled, on_tick's levels, on_exited); only the fills differ:
      entry   the option candle's OPEN of the minute after the signal (live: a market buy right then)
      exits   each option candle from the entry minute on: low <= stop -> stop at the stop level; else high >= target
              -> target at the target level (both in one minute: the stop, the cautious choice; ticks are not in history)
      15:25   the close of the option candle ending at squareOff; the spot exit is that minute's NIFTY close
    option_candles(strike, side) -> {epoch start: candle} (empty when Dhan has none); strikes: the listed strikes.
    Returns (trades, events): trades as live (gross P&L, the paper engine's charges, net), events = the decision log."""
    from datetime import timedelta as _td

    from algo_logic import round_trip_charges
    rows = sorted(candles, key=lambda x: x["time"])
    day = datetime.fromtimestamp(rows[0]["time"], IST).date().isoformat() if rows else ""
    state, log = new_state(day, s), []
    sq = datetime.strptime(s["squareOff"], "%H:%M").time()
    opts = {}  # (strike, side) -> {epoch: candle}

    def series(strike, side):
        if (strike, side) not in opts:
            opts[(strike, side)] = option_candles(strike, side) or {}
        return opts[(strike, side)]

    def note(outs, at):
        for o in outs:
            if o["type"] == "event":
                log.append({"time": at.strftime("%H:%M:%S"), "kind": o["kind"], "trade": o["data"].get("setup", ""),
                            "message": o["message"]})

    pending = None  # an "enter" action waiting for the next minute's open
    last = None
    for c in rows:
        mins, start = minute_of(c["time"])
        if mins < 0:
            continue
        end = start + _td(minutes=1)
        if end.time() >= sq:  # the candle closing at squareOff is not evaluated: everything is sold at its close
            last = (c, start)
            break
        if pending:  # the entry: at this minute's open
            a, pending = pending, None
            atm, strike = strike_for(strikes, a["spot"], a["side"], a["offset"])
            oc = series(strike, a["side"]).get(c["time"]) if strike is not None else None
            if oc is None:
                note(on_entry_failed(state, f"no option history for {fmt(strike)} {a['side']} at {start:%H:%M}"), start)
            else:
                note(on_filled(state, strike, None, oc["open"], a["lots"] * lot_size,
                               f"NIFTY {fmt(strike)} {a['side']} ({expiry})", f"ATM {fmt(atm)}, replay fill at the open"), start)
        o = state["open"]
        if o and not o.get("pending"):  # the premium exits during this minute
            oc = series(o["strike"], o["side"]).get(c["time"])
            if oc is not None:
                o["best"] = max(o.get("best") or 0, oc["high"])
                hit = "stop" if oc["low"] <= o["stop"] else "target" if oc["high"] >= o["target"] else None
                if hit:
                    px = o["stop"] if hit == "stop" else o["target"]
                    at = start + _td(seconds=30)  # inside the minute: this candle may still be the reversal candle
                    note(on_exited(state, c["close"], px, round((px - o["entryPrice"]) * o["qty"], 2),
                                   round_trip_charges(o["entryPrice"], px, o["qty"]), at, hit,
                                   f"replay: option {'low' if hit == 'stop' else 'high'} {fmt(oc['low'] if hit == 'stop' else oc['high'])} "
                                   f"reached the {hit} {fmt(px)} in the {start:%H:%M} minute", s), at)
        outs = on_minute(state, c, s, {"live": True, "capital": 0})
        note(outs, end)
        for a in (x for x in outs if x["type"] == "action" and x["do"] == "enter"):
            pending = a
        last = (c, start)
    o = state["open"]
    if o and not o.get("pending") and last:
        c, start = last
        oc = series(o["strike"], o["side"]).get(c["time"])
        px = oc["close"] if oc else None
        at = datetime.combine(start.date(), sq, IST)
        note(on_exited(state, c["close"], px, round((px - o["entryPrice"]) * o["qty"], 2) if px is not None else None,
                       round_trip_charges(o["entryPrice"], px, o["qty"]) if px is not None else None,
                       at, s["squareOff"], f"{s['squareOff']} square-off (replay: the option's close)", s), at)
    return state["closed"], log
