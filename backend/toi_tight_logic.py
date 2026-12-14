"""
toi_tight_logic.py - the rules of the Trending OI Algo – Tight Exits (docs/strategies/trending-oi-algo-tight.md, ADR 0019).
Pure: no clock, no I/O, no orders. The entries are the Trending OI Algo's: everything not defined here is imported
unchanged from toi_algo_logic.py, which this module never modifies (the classic algo runs exactly as before). Defined
here: the entry with the tight trade fields (and the optional index-stop cap), the entry gate with the day / week
halts, adds without averaging and with the nearest-stop risk guard, no Supertrend trail, and the tight exits
(premium stop, ladder, partial at 1R / the first level, final target, premium trail, time stop, day stop).
"""
from datetime import timedelta

from toi_algo_logic import (_exit_all, action, choose_strike, direction, event, favour, fmt, holds,  # noqa: F401
                            loss_at_stop, new_state, no_trade_reasons, on_add_failed, on_entry_failed, on_exited,
                            on_partial_failed, partial_targets, strike_ladder)
from trending_oi_algo_config import hhmm


def on_candle(state, c, s):
    """Tight Exits: the classic entry rules (toi_algo_logic.on_candle) with the tight trade and the optional stop cap.
    A closed candle. c: {now (candle close, IST), candle, spot (= close), st {"value", "up"} | None,
    vwap (index terms) | None, rsi | None, rows (today's Trending OI rows), dayLow, dayHigh, dayPnl, capital,
    stale (feed stale: no entries)}. Returns events and actions."""
    out = []
    d = direction(c["rows"], c["now"], s)
    state["direction"] = {k: d[k] for k in ("side", "sentiment", "strength", "dots", "flipAt")}
    side = d["side"]
    reasons = [d["reason"]] if d["reason"] else no_trade_reasons(side, c, s)
    reason = "; ".join(reasons) or None
    if reason != state["noTrade"]:
        out.append(event("noTrade" if reason else "clear", f"No trade: {reason}" if reason
                         else f"Conditions clear: {d['sentiment']} {abs(d['strength']):.1f}% ({d['dots']} dots) -> {side} only"))
        state["noTrade"] = reason
    if state["open"]:
        return out + open_candle(state, c, d, s)
    if not side or reason:
        return out
    ok, near = holds(side, c["candle"], c["st"], c["vwap"], s["touchPts"])
    if not ok:
        return out
    what = (f"{side} pullback held at {near}: low {fmt(c['candle']['low'])} high {fmt(c['candle']['high'])}, "
            f"close {fmt(c['candle']['close'])} vs Supertrend {fmt(c['st']['value'])} / VWAP {fmt(c['vwap'])}")
    gate = entry_gate(state, side, c, s)
    if gate:
        out.append(event("skip", f"{what}; no entry: {gate}", side=side))
        return out
    stop = c["dayLow"] if side == "CE" else c["dayHigh"]
    capped = ""
    if s.get("maxStopPts"):  # Tight Exits: the nearer of the day low / high and the cap
        cap = round(c["spot"] - s["maxStopPts"] if side == "CE" else c["spot"] + s["maxStopPts"], 2)
        if (cap > stop) if side == "CE" else (cap < stop):
            capped = f" (capped at {s['maxStopPts']:g} pts; day {'low' if side == 'CE' else 'high'} {fmt(stop)})"
            stop = cap
    dist = abs(c["spot"] - stop)
    if dist / c["spot"] * 100 > s["maxStopPct"]:
        out.append(event("skip", f"{what}; no entry: stop at the day {'low' if side == 'CE' else 'high'} {fmt(stop)} is "
                                 f"{fmt(dist)} pts = {dist / c['spot'] * 100:.2f}% away (> {s['maxStopPct']:g}%)", side=side))
        return out
    stop_dir = "below" if side == "CE" else "above"
    targets = partial_targets(state.get("levels"), side, c["spot"], s["partialMinPts"])
    state["open"] = {"side": side, "lots": s["entryLots"], "entrySpot": c["spot"], "entryAt": c["now"].strftime("%H:%M"),
                     "stop": {"dir": stop_dir, "price": stop}, "initialStop": stop, "risk": dist, "targets": targets,
                     "partials": 0, "breakeven": False, "trailing": False, "adds": {"avg": 0, "pyr": 0},
                     "extreme": c["candle"]["high"] if side == "CE" else c["candle"]["low"], "swing": False}
    state["trades"] += 1
    tight_open(state["open"], s)
    prem = f"premium -{s['premiumStopPct']:g}%" if s["premiumStopPct"] > 0 else "premium stop off"
    out.append(event("entry", f"{what}; enter {side} (size from the risk at the fill) at the next open, stop: index "
                              f"{stop_dir} {fmt(stop)}{capped} ({fmt(dist)} pts = R) or {prem}; "
                              f"{tight_plan(state['open'], s)}", side=side))
    out.append(action("enter", side=side, lots=s["entryLots"], spot=c["spot"], stop=state["open"]["stop"]))
    return out


def entry_gate(state, side, c, s):
    """Why no new entry now ('' = allowed): the kill switch, entry hours, trades today, a stopped direction, the day
    loss, the feed."""
    if c.get("halted"):
        return "stopped by the kill switch"
    t = c["now"].time()
    if not hhmm(s["entryFrom"]) <= t <= hhmm(s["entryTo"]):
        return f"entries only {s['entryFrom']}-{s['entryTo']}"
    if state["trades"] >= s["maxTrades"]:
        return f"{s['maxTrades']} trades already today"
    if side in state["stopped"]:
        return f"the {side} stop loss was hit today: no new {side} entry"
    limit = s["dayLossStopPct"] / 100 * c["capital"]
    if c["dayPnl"] <= -limit:
        return f"day loss {fmt(c['dayPnl'])} reached -{s['dayLossStopPct']:g}% of capital"
    if state.get("dayHalt") or state.get("weekHalt"):
        return state.get("dayHalt") or state.get("weekHalt")
    if c.get("stale"):
        return "live feed stale"
    return ""


def open_candle(state, c, d, s):
    """A closed candle while a trade is open: pyramiding on a pullback that holds (no Supertrend trail here)."""
    o = state["open"]
    if o.get("exiting") or o.get("partialPending") or o.get("adding"):
        return []
    return _tight_candle(state, c, d, s)


def _maybe_add(state, c, d, s, near, swing):
    o, side = state["open"], state["open"]["side"]
    against = favour(side, c["spot"], o["entrySpot"]) < 0
    kind = "avg" if against else "pyr" if swing else None
    if kind is None:
        return []  # in favour without a new swing high / low since the last add: nothing to add
    if kind == "avg" and not s.get("averagingEnabled", True):
        return []  # averaging switched off (Tight Exits)
    name = "Averaging" if kind == "avg" else "Pyramiding"
    add = s["avgAddLots"] if kind == "avg" else s["pyrAddLots"]
    cap = min(s["avgMaxLots"] if kind == "avg" else s["pyrMaxLots"], s["maxLots"])
    head = f"{name} pullback held at {near} (close {fmt(c['candle']['close'])})"
    why = ""
    if c.get("halted"):
        why = "stopped by the kill switch"
    elif o["partials"]:
        why = "no adds after a partial exit"
    elif d["side"] != side:
        why = f"Trending OI no longer supports {side} ({d['reason'] or d['sentiment']})"
    elif not hhmm(s["entryFrom"]) <= c["now"].time() <= hhmm(s["entryTo"]):
        why = f"adds only {s['entryFrom']}-{s['entryTo']}"
    elif o["lots"] + add > cap:
        why = f"{o['lots']} lots open + {add} would pass the {cap}-lot {name.lower()} cap"
    elif o.get("avg") is None or c.get("optionLtp") is None:
        why = "no option price yet"
    else:
        loss = loss_at_stop(o, c["optionLtp"], c.get("delta") or s["deltaFallback"], c["spot"], add, c.get("lotSize") or 65)
        cap_rs = s["addRiskMax"]
        if o.get("profile") == "tight":  # the nearest of the index and premium stops; this algo's risk per trade
            loss = min(loss, premium_stop_loss(o, c["optionLtp"], add, c.get("lotSize") or 65))
            cap_rs = o["tight"]["riskPerTradeMax"]
        if loss > cap_rs:
            why = f"risk guard: loss if the stop hits now would be {fmt(round(loss))} (> {fmt(cap_rs)})"
    if kind == "pyr":
        o["swing"] = False  # this swing's pullback is used, added or not
    if why:
        return [event("skip", f"{head}; no add: {why}", side=side)]
    o["adding"] = kind
    return [event("add", f"{head}: add {add} lot{'s' if add > 1 else ''} ({name.lower()}) -> {o['lots'] + add} lots; "
                         f"stop stays {o['stop']['dir']} {fmt(o['stop']['price'])}", side=side),
            action("add", side=side, lots=add, kind=kind, spot=c["spot"])]

def on_tick(state, spot, now, s, option_ltp=None):
    """Index tick (with the open option's LTP) of a tight trade."""
    o = state["open"]
    if not o or o.get("exiting"):
        return []
    return tight_tick(state, spot, now, s, option_ltp)


def on_filled(state, strike, security_id, avg, note="", now=None):
    o = state["open"]
    o.update(strike=strike, securityId=security_id, avg=avg)
    _tight_filled(o, now)
    return [event("info", f"Entry filled: {o['lots']} lots {fmt(strike)} {o['side']} @ {fmt(avg)}" + (f" ({note})" if note else ""),
                  side=o["side"])]


def on_add_filled(state, lots, price):
    o = state["open"]
    kind = o.pop("adding")
    qty_old = o["lots"]
    o["avg"] = round((o["avg"] * qty_old + price * lots) / (qty_old + lots), 4)
    o["lots"] += lots
    o["adds"][kind] += 1
    o["premStop"] = premium_stop(o)  # follows the new average
    return [event("info", f"Add filled: {lots} lot{'s' if lots > 1 else ''} @ {fmt(price)}; {o['lots']} lots, average "
                          f"{fmt(o['avg'])}", side=o["side"])]


def on_partial_filled(state, lots, price, pnl):
    """Sold `lots` at the partial: the premium trail starts at that price."""
    o = state["open"]
    o.pop("partialPending", None)
    o["lots"] -= lots
    o["partials"] += 1
    o["booked"] = round(o.get("booked", 0.0) + pnl, 2)
    o["trailOn"], o["trailHigh"] = True, price
    return [event("info", f"Partial exit filled: {lots} lot{'s' if lots > 1 else ''} @ {fmt(price)} ({fmt(pnl)}); "
                          f"{o['lots']} lot{'s' if o['lots'] > 1 else ''} left; premium trail "
                          f"-{o['tight']['premiumTrailPct']:g}% from the high starts at {fmt(price)}", side=o["side"])]


# ================================================================ the tight exits
TIGHT_KEYS = ("premiumStopPct", "beAtR", "lock1AtR", "lock1R", "lock2AtR", "lock2R", "partialAtR", "finalTargetR",
              "premiumTrailPct", "timeStopR", "timeStopMin", "riskPerTradeMax")  # kept on the open trade at entry


def tight_open(o, s):
    """New trade fields: the profile, its settings at entry (kept for the trade), the ladder and trail state."""
    o.update(profile="tight", tight={k: s[k] for k in TIGHT_KEYS}, lockStep=0, stopKind="index", mfe=0.0,
             premStop=None, trailOn=False, trailHigh=None, timeStopAt=None, timeOk=False, partialPoint=False)


def tight_plan(o, s):
    t, R = o["tight"], o["risk"]
    lv = o["targets"]
    return (f"breakeven at {t['beAtR']:g}R, index stop to +{t['lock1R']:g}R at {t['lock1AtR']:g}R and +{t['lock2R']:g}R at "
            f"{t['lock2AtR']:g}R; half at {t['partialAtR']:g}R ({fmt(_at_r(o, t['partialAtR']))})"
            + (f" or {lv[0][0]} {fmt(lv[0][1])}" if lv else "") + ", the rest at "
            + (f"{lv[1][0]} {fmt(lv[1][1])} or " if len(lv) > 1 else "") + f"{t['finalTargetR']:g}R ({fmt(_at_r(o, t['finalTargetR']))}),"
            f" premium trail -{t['premiumTrailPct']:g}%; "
            + (f"time stop {t['timeStopMin']:g} min without {t['timeStopR']:g}R" if t["timeStopMin"] > 0 else "time stop off")
            + f" (R = {fmt(R)} pts)")


def _at_r(o, k):
    """The index price k R in favour of the entry."""
    return o["entrySpot"] + (1 if o["side"] == "CE" else -1) * k * o["risk"]


def premium_stop(o):
    """The premium stop price, or None when premiumStopPct is 0 (off)."""
    pct = o["tight"]["premiumStopPct"]
    return round(o["avg"] * (1 - pct / 100), 2) if o.get("avg") and pct > 0 else None


def premium_stop_loss(o, ltp, add_lots, lot_size):
    """Rupees lost at the premium stop with the add included (the stop follows the average after the add); infinite
    when the premium stop is off (the index stop is then the only one)."""
    if o["tight"]["premiumStopPct"] <= 0:
        return float("inf")
    qty_now, qty_add = o["lots"] * lot_size, add_lots * lot_size
    avg_after = (o["avg"] * qty_now + ltp * qty_add) / (qty_now + qty_add)
    return avg_after * o["tight"]["premiumStopPct"] / 100 * (qty_now + qty_add)


def size_lots(s, lot_size, delta, stop_pts, price, day_net):
    """Risk-based size (rules 3, 11): est. loss per lot = lot x min(delta x stop pts, premiumStopPct% x price);
    lots = min(entryLots, floor(risk / that)), risk halved once the day's net reached dayProfitProtect.
    Returns (lots, the numbers as text)."""
    risk = s["riskPerTradeMax"]
    half = day_net is not None and day_net >= s["dayProfitProtect"]
    if half:
        risk /= 2
    prem_on = s["premiumStopPct"] > 0  # off: the index stop alone bounds the loss
    by_delta, by_prem = abs(delta) * stop_pts, (s["premiumStopPct"] / 100 * price if prem_on else float("inf"))
    per_lot = lot_size * min(by_delta, by_prem)
    full = int(s["entryLots"])
    lots = min(full, int(risk // per_lot)) if per_lot > 0 else full
    skip = s.get("riskSkipNotSizeDown") and lots < full
    text = (f"est. loss per lot {fmt(round(per_lot, 2))} = {lot_size} x "
            + (f"min({abs(delta):g} x {fmt(stop_pts)} pts, {s['premiumStopPct']:g}% x {fmt(price)})" if prem_on
               else f"{abs(delta):g} x {fmt(stop_pts)} pts (premium stop off)")
            + f"; lots = min({s['entryLots']}, floor({fmt(risk)} / {fmt(round(per_lot, 2))})) = {lots}"
            + (f" (half risk: day net {fmt(day_net)} >= {fmt(s['dayProfitProtect'])})" if half else "")
            + (f"; under {full} lots: skipped (no size-down)" if skip else ""))
    return (0 if skip else max(lots, 0)), text


def _tight_filled(o, now):
    o["premStop"] = premium_stop(o)
    o["trailHigh"] = None
    if now is not None and o["tight"]["timeStopMin"] > 0:  # 0: the time stop is off
        o["timeStopAt"] = (now + timedelta(minutes=o["tight"]["timeStopMin"])).strftime("%H:%M:%S")


def _tight_candle(state, c, d, s):
    """Closed candle with a tight trade open: pyramiding on a pullback that holds (no Supertrend trail here)."""
    o = state["open"]
    side, cd, st = o["side"], c["candle"], c["st"]
    out = []
    swing_before = o["swing"]
    new_extreme = cd["high"] > o["extreme"] if side == "CE" else cd["low"] < o["extreme"]
    if c["vwap"] is not None and st is not None:
        ok, near = holds(side, cd, st, c["vwap"], s["touchPts"])
        if ok:
            out += _maybe_add(state, c, d, s, near, swing_before)
    if new_extreme:
        o["extreme"] = cd["high"] if side == "CE" else cd["low"]
        o["swing"] = True
    return out


def _ladder(o):
    """Rule 5: breakeven at beAtR, the index stop to entry + lock1R / lock2R in favour at lock1AtR / lock2AtR (on the
    best excursion so far). A stop only ever tightens."""
    t, R, side, out = o["tight"], o["risk"], o["side"], []
    m = o["mfe"]
    if o["lockStep"] < 1 and m >= t["beAtR"] * R:
        o["lockStep"] = 1
        out.append(event("stopMove", f"{t['beAtR']:g}R in favour ({fmt(m)} of R {fmt(R)} pts): breakeven - exit if the option "
                                     f"falls back to the average {fmt(o.get('avg'))}", side=side))
    for step, at_r, lock_r in ((2, t["lock1AtR"], t["lock1R"]), (3, t["lock2AtR"], t["lock2R"])):
        if o["lockStep"] < step and m >= at_r * R:
            o["lockStep"] = step
            new = round(_at_r(o, lock_r), 2)
            old = o["stop"]["price"]
            tighter = new > old if side == "CE" else new < old
            if tighter:
                o["stop"]["price"], o["stopKind"] = new, "lock"
                out.append(event("stopMove", f"{at_r:g}R in favour: index stop {fmt(old)} -> {fmt(new)} (entry + {lock_r:g}R)",
                                 side=side))
            else:
                out.append(event("stopMove", f"{at_r:g}R in favour: index stop stays {fmt(old)} (already tighter than "
                                             f"entry + {lock_r:g}R = {fmt(new)})", side=side))
    return out


def tight_tick(state, spot, now, s, ltp):
    """Index tick (with the option's LTP) of a tight trade: square-off, the ladder, then the first exit that applies -
    index / lock stop, premium stop, breakeven, premium trail, time stop - then the partial point and the final
    target. Only the index stop (never moved) and the premium stop block the direction for the day."""
    o = state["open"]
    side, t, R = o["side"], o["tight"], o["risk"]
    if now.time() >= hhmm(s["squareOff"]):
        return _exit_all(o, f"{s['squareOff']} square-off: exit all {o['lots']} lots", "square-off", spot)
    f = favour(side, spot, o["entrySpot"])
    if f > o["mfe"]:
        o["mfe"] = round(f, 2)
    out = _ladder(o)
    if not o["timeOk"] and o["mfe"] >= t["timeStopR"] * R:
        o["timeOk"] = True
    st = o["stop"]
    if st["dir"] == "below" and spot < st["price"] or st["dir"] == "above" and spot > st["price"]:
        initial = o["stopKind"] == "index"
        if initial and side not in state["stopped"]:
            state["stopped"].append(side)
        what = "Stop loss" if initial else "Lock stop"
        return out + _exit_all(o, f"{what}: index {fmt(spot)} {st['dir']} {fmt(st['price'])}: exit all {o['lots']} lots",
                               "stop loss" if initial else "lock stop", spot)
    avg = o.get("avg")
    if ltp is not None and o.get("premStop") is not None and ltp <= o["premStop"]:
        if side not in state["stopped"]:
            state["stopped"].append(side)
        return out + _exit_all(o, f"Premium stop: option {fmt(ltp)} <= {fmt(o['premStop'])} (average {fmt(avg)} - "
                                  f"{t['premiumStopPct']:g}%): exit all {o['lots']} lots", "premium stop", spot)
    if o["lockStep"] >= 1 and ltp is not None and avg is not None and ltp <= avg:
        return out + _exit_all(o, f"Breakeven: option {fmt(ltp)} back to the average {fmt(avg)}: exit all {o['lots']} lots",
                               "breakeven", spot)
    if o["trailOn"] and ltp is not None:
        if o["trailHigh"] is None or ltp > o["trailHigh"]:
            o["trailHigh"] = ltp
        elif ltp <= o["trailHigh"] * (1 - t["premiumTrailPct"] / 100):
            return out + _exit_all(o, f"Premium trail: option {fmt(ltp)} <= {fmt(o['trailHigh'])} high - "
                                      f"{t['premiumTrailPct']:g}%: exit all {o['lots']} lots", "premium trail", spot)
    if not o["timeOk"] and o.get("timeStopAt") and now.strftime("%H:%M:%S") >= o["timeStopAt"]:
        return out + _exit_all(o, f"Time stop: not {t['timeStopR']:g}R in favour by {o['timeStopAt'][:5]} (best "
                                  f"{fmt(o['mfe'])} of {fmt(t['timeStopR'] * R)} pts): exit all {o['lots']} lots", "time stop", spot)
    if o.get("partialPending") or o.get("adding"):
        return out
    lv = o["targets"]
    if not o["partials"] and not o["partialPoint"]:
        at_r = f >= t["partialAtR"] * R
        at_lv = bool(lv) and favour(side, spot, lv[0][1]) >= 0
        if not (at_r or at_lv):
            return out
        why = (f"{lv[0][0]} {fmt(lv[0][1])} reached" if at_lv else f"{t['partialAtR']:g}R in favour ({fmt(f)} pts)") + f" (index {fmt(spot)})"
        if o["lots"] > 1:
            n = max(1, o["lots"] // 2)
            o["partialPending"] = n
            return out + [event("partial", f"{why}: sell {n} of {o['lots']} lots; the rest runs to the final target with "
                                           f"the premium trail", side=side),
                          action("partial", side=side, lots=n, level=lv[0][0] if at_lv else f"{t['partialAtR']:g}R", spot=spot)]
        o["partialPoint"] = True
        o["trailOn"], o["trailHigh"] = True, ltp
        return out + [event("partial", f"{why}: 1 lot open, no partial; the premium trail starts at {fmt(ltp)} with the lock "
                                       f"ladder", side=side)]
    second = lv[1] if len(lv) > 1 else None
    if f >= t["finalTargetR"] * R or (second and favour(side, spot, second[1]) >= 0):
        what = f"{second[0]} {fmt(second[1])}" if second and favour(side, spot, second[1]) >= 0 else f"{t['finalTargetR']:g}R"
        return out + _exit_all(o, f"Final target {what} reached (index {fmt(spot)}): exit the last {o['lots']} "
                                  f"lot{'s' if o['lots'] > 1 else ''}", "final target", spot)
    return out


def day_stop(state, spot, day_pnl, limit):
    """Rule 9: the day's P&L of this account reached -limit: halt entries for the day (kept in the state, so a restart
    doesn't resume them) and exit the open trade, if any. [] when already halted."""
    if state.get("dayHalt"):
        return []
    state["dayHalt"] = f"day stop: P&L {fmt(day_pnl)} <= -{fmt(limit)}: no new entries today"
    out = [event("halt", f"Day stop: P&L {fmt(day_pnl)} reached -{fmt(limit)}: no new entries today"
                         + ("; exit the open trade" if state.get("open") else ""))]
    o = state.get("open")
    if o and not o.get("exiting") and o.get("securityId"):
        out += _exit_all(o, f"Day stop: exit all {o['lots']} lots", "day stop", spot)
    return out
