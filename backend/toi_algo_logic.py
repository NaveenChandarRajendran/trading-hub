"""
toi_algo_logic.py - the Trending OI Algo's rules (docs/strategies/trending-oi-algo.md) as a state machine. Pure: no
clock, no I/O, no orders. The runner (toi_algo_service.py) feeds it closed index candles (3 minutes by default) and index ticks with
their indicator values, and carries out the actions it returns; every decision also comes back as an event for the
decision log. `s` is the settings dict (trending_oi_algo_config.merged); NIFTY only.

State (a plain dict stored as JSON, so a restart resumes exactly where it was):
  day, levels {"R1".."S3"} locked at 09:30, trades (entries today), stopped ["CE" | "PE"] (directions whose stop loss
  was hit today: no new entry that way), noTrade (the current no-trade reason or None = clear, logged when it
  changes; the day's first verdict is always logged), direction
  (the last direction verdict, for the page), open (the open trade or None), closed (today's closed trades).
Open trade: {side, lots, entrySpot, entryAt, stop: {"dir", "price"}, initialStop, risk (index points to the stop),
  targets [partial-exit levels], partials (done), breakeven / trailing (flags), adds {"avg", "pyr"}, extreme (highest high
  (CE) / lowest low (PE) since the entry), swing (a new swing high / low waiting for its pullback), strike?, avg?}.
  The runner fills strike / avg once the paper order fills (on_filled), or undoes the entry (on_entry_failed); adds and
  partial exits are pending until their fills come back (on_add_filled / on_partial_filled).

Adds (rules 7-11), on a closed candle that holds (rule 3) while Trending OI still gives this direction, before the first
partial exit and inside the entry hours: averaging when the index is on the losing side of the entry (+avgAddLots up to
avgMaxLots), pyramiding after a new swing high / low since the entry (+pyrAddLots up to pyrMaxLots), never past maxLots,
and only when the loss if the stop hits now (new lots included) stays within addRiskMax.
Exits (rules 12-15): partial exits at the targets (ticks), then breakeven on the option average (ticks) and the
Supertrend trail (closed candles); with no target, breakeven + trail once the index is breakevenAtR x risk in favour.
The stop loss and the 15:15 square-off exit everything.
"""
from datetime import datetime, timedelta

from trending_oi_algo_config import hhmm

SIDE_OF = {"Bullish": "CE", "Bearish": "PE"}


def new_state(day):
    return {"day": day, "levels": None, "levelsAt": None, "trades": 0, "stopped": [], "noTrade": "not checked yet",
            "direction": None, "open": None, "closed": []}


def event(kind, message, **data):
    return {"type": "event", "kind": kind, "message": message, "data": data}


def action(do, **data):
    return {"type": "action", "do": do, **data}


def fmt(x):
    return "-" if x is None else f"{x:,.2f}".rstrip("0").rstrip(".")


def strength_dots(pct):
    """Dots on the Trending OI strength pill (trending-oi/logic/api.ts strengthDots): >=60 3, >=40 2, >=20 1."""
    a = abs(pct)
    return 3 if a >= 60 else 2 if a >= 40 else 1 if a >= 20 else 0


def _ts(row):
    return datetime.fromisoformat(row["ts"].replace(" ", "T"))


# ---------------------------------------------------------------- rule 1 / 2: direction, no-trade filters
def direction(rows, now, s):
    """rows: today's Trending OI rows (calc.py) of the candle timeframe, oldest first. Returns {"side": "CE" | "PE" | None,
    "sentiment", "strength", "dots", "flipAt": "HH:MM" | None, "reason": "" | why there is no direction}."""
    if not rows:
        return {"side": None, "sentiment": None, "strength": None, "dots": 0, "flipAt": None, "reason": "no Trending OI data yet"}
    last = rows[-1]
    strength, sentiment = float(last["strengthPct"]), last["sentiment"]
    dots = strength_dots(strength)
    flip_at = None
    for prev, row in zip(rows, rows[1:]):
        if row["sentiment"] != prev["sentiment"]:
            flip_at = _ts(row)
    out = {"side": None, "sentiment": sentiment, "strength": round(strength, 2), "dots": dots,
           "flipAt": flip_at.strftime("%H:%M") if flip_at else None, "reason": ""}
    naive_now = now.replace(tzinfo=None)
    if abs(strength) < s["toiStrengthMin"] or dots < s["toiDotsMin"]:
        out["reason"] = f"unclear: Trending OI {sentiment} {abs(strength):.1f}% with {dots} dot(s) (need >= {s['toiStrengthMin']:g}% and {s['toiDotsMin']} dots)"
    elif flip_at and naive_now - flip_at < timedelta(minutes=s["flipLookbackMin"]):
        out["reason"] = f"unclear: Trending OI turned {sentiment} at {out['flipAt']} (less than {s['flipLookbackMin']} min ago)"
    else:
        out["side"] = SIDE_OF.get(sentiment)
    return out


def no_trade_reasons(side, c, s):
    """Weak day and over-extended checks for a direction. c: {now, spot, vwap, rsi, dayLow, dayHigh}. [] = clear."""
    out = []
    if c["vwap"] is None or c.get("st") is None or c["rsi"] is None:
        out.append("indicators not ready (Supertrend / VWAP / RSI)")
        return out
    spot = c["spot"]
    if c["now"].time() >= hhmm(s["weakDayFrom"]) and c["dayLow"] is not None:
        rng = (c["dayHigh"] - c["dayLow"]) / spot * 100
        if rng < s["weakDayRangePct"]:
            out.append(f"weak day: range {fmt(c['dayHigh'] - c['dayLow'])} pts = {rng:.2f}% of spot (< {s['weakDayRangePct']:g}%)")
    dist = abs(spot - c["vwap"]) / spot * 100
    if dist > s["maxVwapDistPct"]:
        out.append(f"over-extended: {dist:.2f}% from VWAP {fmt(c['vwap'])} (> {s['maxVwapDistPct']:g}%)")
    if side == "CE" and c["rsi"] > s["rsiMaxCE"]:
        out.append(f"over-extended: RSI {c['rsi']:.1f} > {s['rsiMaxCE']:g} for CE")
    if side == "PE" and c["rsi"] < s["rsiMinPE"]:
        out.append(f"over-extended: RSI {c['rsi']:.1f} < {s['rsiMinPE']:g} for PE")
    return out


# ---------------------------------------------------------------- rule 3: the pullback that holds
def holds(side, candle, st, vwap, touch):
    """CE: the candle's low came within `touch` points of Supertrend or VWAP (or through it) and it closed above both.
    PE mirrors with the high and below both. Returns (bool, which level was touched or '')."""
    st_v = st["value"]
    if side == "CE":
        near = [n for n, lv in (("Supertrend", st_v), ("VWAP", vwap)) if candle["low"] <= lv + touch]
        ok = bool(near) and candle["close"] > st_v and candle["close"] > vwap
    else:
        near = [n for n, lv in (("Supertrend", st_v), ("VWAP", vwap)) if candle["high"] >= lv - touch]
        ok = bool(near) and candle["close"] < st_v and candle["close"] < vwap
    return ok, " / ".join(near)


# ---------------------------------------------------------------- rule 4: strike
def strike_ladder(strikes, spot, side, order=("1ITM", "ATM", "2ITM")):
    """[(label, strike)] in the order to try: 1 ITM (CE one strike below ATM, PE one above), then the fallbacks."""
    ks = sorted(strikes)
    if not ks:
        return []
    atm = min(ks, key=lambda k: (abs(k - spot), k))
    i = ks.index(atm)
    step = -1 if side == "CE" else 1  # in the money: CE below spot, PE above
    pick = {"ATM": i, "1ITM": i + step, "2ITM": i + 2 * step}
    return [(lb, ks[j]) for lb, j in ((lb, pick[lb]) for lb in order) if 0 <= j < len(ks)]


def choose_strike(strikes, spot, side, why_not, fallback=("ATM", "2ITM")):
    """The first liquid strike of 1 ITM, then `fallback` (why_not(strike) = '' when liquid, else the reason).
    Returns (label, strike, note) or (None, None, why none)."""
    tried = []
    for label, k in strike_ladder(strikes, spot, side, ("1ITM", *fallback)):
        why = why_not(k)
        if not why:
            note = "" if label == "1ITM" else f"1 ITM not liquid ({'; '.join(tried)}): using {label} {fmt(k)} {side}"
            return label, k, note
        tried.append(f"{fmt(k)} {side} {why}")
    return None, None, "no liquid strike: " + "; ".join(tried) if tried else "no strikes"


# ---------------------------------------------------------------- the candle step
def on_candle(state, c, s):
    """A closed candle. c: {now (candle close, IST), candle, spot (= close), st {"value", "up"} | None,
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
    if s.get("exitProfile") == "tight" and s.get("maxStopPts"):  # Tight Exits: the nearer of the day low / high and the cap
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
    if s.get("exitProfile") == "tight":
        tight_open(state["open"], s)
        prem = f"premium -{s['premiumStopPct']:g}%" if s["premiumStopPct"] > 0 else "premium stop off"
        out.append(event("entry", f"{what}; enter {side} (size from the risk at the fill) at the next open, stop: index "
                                  f"{stop_dir} {fmt(stop)}{capped} ({fmt(dist)} pts = R) or {prem}; "
                                  f"{tight_plan(state['open'], s)}", side=side))
        out.append(action("enter", side=side, lots=s["entryLots"], spot=c["spot"], stop=state["open"]["stop"]))
        return out
    tgt = (" / ".join(f"{n} {fmt(v)}" for n, v in targets) if targets
           else f"none {s['partialMinPts']:g}+ pts beyond: breakeven at {s['breakevenAtR']:g}R")
    out.append(event("entry", f"{what}; enter {side} {s['entryLots']} lots at the next open, stop: index {stop_dir} "
                              f"{fmt(stop)} ({fmt(dist)} pts); partial exits: {tgt}", side=side))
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
    if s.get("exitProfile") == "tight" and (state.get("dayHalt") or state.get("weekHalt")):
        return state.get("dayHalt") or state.get("weekHalt")
    if c.get("stale"):
        return "live feed stale"
    return ""


# ---------------------------------------------------------------- rule 12: partial-exit targets
def partial_targets(levels, side, entry, min_pts):
    """The first two locked levels beyond the entry in the trade direction (CE: R levels above, PE: S levels below),
    counting only those at least min_pts beyond it: [("R1", 23300.0), ...] nearest first."""
    if not levels:
        return []
    if side == "CE":
        lv = sorted((v, n) for n, v in levels.items() if n.startswith("R") and v is not None and v >= entry + min_pts)
    else:
        lv = sorted(((v, n) for n, v in levels.items() if n.startswith("S") and v is not None and v <= entry - min_pts),
                    reverse=True)
    return [(n, v) for v, n in lv[:2]]


def favour(side, spot, ref):
    """Index points in the trade's favour from ref."""
    return spot - ref if side == "CE" else ref - spot


# ---------------------------------------------------------------- rules 7-11: adds (closed candles)
def open_candle(state, c, d, s):
    """A closed candle while a trade is open: the Supertrend trail, then an add on a pullback that holds.
    c also carries optionLtp, delta and lotSize (the open strike's, for the risk guard)."""
    o = state["open"]
    if o.get("exiting") or o.get("partialPending") or o.get("adding"):
        return []
    side, cd, st = o["side"], c["candle"], c["st"]
    if o.get("profile") == "tight":
        return _tight_candle(state, c, d, s)
    if o["trailing"] and st and (cd["close"] < st["value"] if side == "CE" else cd["close"] > st["value"]):
        return _exit_all(o, f"Supertrend trail: close {fmt(cd['close'])} {'below' if side == 'CE' else 'above'} "
                            f"Supertrend {fmt(st['value'])}: exit the last {o['lots']} lots", "Supertrend trail", c["spot"])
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


def loss_at_stop(o, ltp, delta, spot, add_lots, lot_size):
    """Rupees lost if the stop hits now, the add included: option price at the stop = LTP - |delta| x (index points to
    the stop), at least 0.05; loss = (average after the add - that price) x quantity after the add."""
    to_stop = abs(spot - o["stop"]["price"])
    at_stop = max(0.05, ltp - abs(delta) * to_stop)
    qty_now, qty_add = o["lots"] * lot_size, add_lots * lot_size
    avg_after = (o["avg"] * qty_now + ltp * qty_add) / (qty_now + qty_add)
    return (avg_after - at_stop) * (qty_now + qty_add)


# ---------------------------------------------------------------- ticks: stop, partial exits, breakeven, 15:15
def on_tick(state, spot, now, s, option_ltp=None):
    """Index tick (with the open option's LTP): square-off, stop loss, the breakeven exit, partial exits, the 1R
    breakeven."""
    o = state["open"]
    if not o or o.get("exiting"):
        return []
    if o.get("profile") == "tight":
        return tight_tick(state, spot, now, s, option_ltp)
    side = o["side"]
    if now.time() >= hhmm(s["squareOff"]):
        return _exit_all(o, f"{s['squareOff']} square-off: exit all {o['lots']} lots", "square-off", spot)
    st = o["stop"]
    if st["dir"] == "below" and spot < st["price"] or st["dir"] == "above" and spot > st["price"]:
        if side not in state["stopped"]:
            state["stopped"].append(side)
        return _exit_all(o, f"Stop loss: index {fmt(spot)} {st['dir']} {fmt(st['price'])}: exit all {o['lots']} lots",
                         "stop loss", spot)
    if o["breakeven"] and option_ltp is not None and o.get("avg") is not None and option_ltp <= o["avg"]:
        return _exit_all(o, f"Breakeven: option {fmt(option_ltp)} back to the average {fmt(o['avg'])}: exit the last "
                            f"{o['lots']} lots", "breakeven", spot)
    if o.get("partialPending") or o.get("adding"):
        return []
    if o["partials"] < len(o["targets"]):
        name, level = o["targets"][o["partials"]]
        if favour(side, spot, level) >= 0:
            n = max(1, o["lots"] // 2)
            if n >= o["lots"]:  # half of the last lot is the last lot: an ordinary exit closes the trade
                return _exit_all(o, f"{name} {fmt(level)} reached (index {fmt(spot)}): exit the last {o['lots']} lot",
                                 f"{name} partial", spot)
            o["partialPending"] = n
            first = o["partials"] == 0
            return [event("partial", f"{name} {fmt(level)} reached (index {fmt(spot)}): sell {n} of {o['lots']} lots"
                                     + ("; the stop for the rest moves to breakeven, then the Supertrend trail" if first else ""),
                          side=side),
                    action("partial", side=side, lots=n, level=name, spot=spot)]
    elif not o["targets"] and not o["breakeven"] and favour(side, spot, o["entrySpot"]) >= s["breakevenAtR"] * o["risk"]:
        o["breakeven"] = o["trailing"] = True
        return [event("stopMove", f"{s['breakevenAtR']:g}R in favour (index {fmt(spot)}, R = {fmt(o['risk'])} pts) with no "
                                  f"level to book: stop to breakeven {fmt(o.get('avg'))}, then the Supertrend trail", side=side)]
    return []


def _exit_all(o, message, reason, spot):
    o["exiting"] = True
    return [event("exit", message, side=o["side"]),
            action("exit", side=o["side"], lots=o["lots"], reason=reason, spot=spot)]


def on_filled(state, strike, security_id, avg, note="", now=None):
    o = state["open"]
    o.update(strike=strike, securityId=security_id, avg=avg)
    if o.get("profile") == "tight":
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
    if o.get("profile") == "tight":
        o["premStop"] = premium_stop(o)  # follows the new average
    return [event("info", f"Add filled: {lots} lot{'s' if lots > 1 else ''} @ {fmt(price)}; {o['lots']} lots, average "
                          f"{fmt(o['avg'])}", side=o["side"])]


def on_add_failed(state, why):
    o = state["open"]
    o.pop("adding", None)
    return [event("skip", f"Add not placed: {why}", side=o["side"])]


def on_partial_filled(state, lots, price, pnl):
    """Sold `lots` at a partial exit. The first one moves the stop to breakeven and starts the Supertrend trail."""
    o = state["open"]
    o.pop("partialPending", None)
    o["lots"] -= lots
    o["partials"] += 1
    o["booked"] = round(o.get("booked", 0.0) + pnl, 2)
    if o.get("profile") == "tight":
        o["trailOn"], o["trailHigh"] = True, price
        return [event("info", f"Partial exit filled: {lots} lot{'s' if lots > 1 else ''} @ {fmt(price)} ({fmt(pnl)}); "
                              f"{o['lots']} lot{'s' if o['lots'] > 1 else ''} left; premium trail "
                              f"-{o['tight']['premiumTrailPct']:g}% from the high starts at {fmt(price)}", side=o["side"])]
    o["breakeven"] = o["trailing"] = True
    return [event("info", f"Partial exit filled: {lots} lot{'s' if lots > 1 else ''} @ {fmt(price)} ({fmt(pnl)}); "
                          f"{o['lots']} lots left, stop at breakeven {fmt(o['avg'])}", side=o["side"])]


def on_partial_failed(state, why):
    o = state["open"]
    o.pop("partialPending", None)
    return [event("skip", f"Partial exit not filled: {why} (tried again on the next tick)", side=o["side"])]


def on_entry_failed(state, why):
    """The paper order could not fill (no liquid strike, no depth, funds): the entry is undone and not counted."""
    o = state["open"]
    state["open"] = None
    state["trades"] = max(0, state["trades"] - 1)
    return [event("skip", f"Entry not placed: {why}", side=o["side"] if o else None)]


def on_exited(state, exit_spot, pnl, now):
    """The runner sold every open lot: the trade is closed."""
    o = state["open"]
    state["open"] = None
    state["closed"].append({**{k: v for k, v in o.items() if k != "exiting"}, "exitSpot": exit_spot, "pnl": pnl,
                            "exitAt": now.strftime("%H:%M")})
    return [event("info", f"Trade closed: {o['side']} P&L {fmt(pnl)}", side=o["side"])]


# ================================================================ the Tight Exits profile (s["exitProfile"] == "tight")
# docs/strategies/trending-oi-algo-tight.md, ADR 0019. Only trades opened with that profile (o["profile"] == "tight")
# take these paths; the classic algo's never do. R = |entry index - initial index stop|; "in favour" on the index.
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
