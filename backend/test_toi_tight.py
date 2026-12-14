"""Trending OI Algo – Tight Exits (toi_tight_config.py, toi_algo_logic tight_*, ADR 0019). Each exit rule's trigger
and its "not yet" case, risk sizing (2 lots / 1 lot / skip / half risk), no averaging, the pyramiding risk guard on the
nearest stop, the ladder never loosening, the 1-lot path, which exits block a direction, day / week stops (own account
only, kept over a restart), exitProfile config-only, restart of the new fields, and the 2026-12-14 PE trade."""
import json
import os
from datetime import datetime, timedelta

import pytest

import toi_algo_logic as L
import toi_tight_config as T
from store import IST
from toi_algo_replay import SCEN, Replay
from toi_algo_service import ToiAlgoService

DAY = "2026-12-14"
S = {**T.DEFAULTS, "exitProfile": "tight"}


def at(hms):
    return datetime.fromisoformat(f"{DAY}T{hms}").replace(tzinfo=IST)


def trade(side="PE", entry=25942.20, stop=26045.05, lots=2, avg=130.0, targets=(("S1", 25800.0), ("S2", 25700.0)),
          filled="10:18:10", **s):
    """A filled tight trade (the 14-Dec PE by default: R 102.85)."""
    st = L.new_state(DAY)
    o = {"side": side, "lots": lots, "entrySpot": entry, "entryAt": filled[:5],
         "stop": {"dir": "above" if side == "PE" else "below", "price": stop}, "initialStop": stop,
         "risk": round(abs(entry - stop), 2), "targets": [list(t) for t in targets], "partials": 0, "breakeven": False,
         "trailing": False, "adds": {"avg": 0, "pyr": 0}, "extreme": entry, "swing": False}
    L.tight_open(o, {**S, **s})
    st["open"] = o
    L.on_filled(st, 26000.0, 7, avg, now=at(filled))
    return st


def tick(st, spot, hms, ltp, **s):
    return L.on_tick(st, spot, at(hms), {**S, **s}, ltp)


def acts(out):
    return [o for o in out if o["type"] == "action"]


def reason(out):
    a = acts(out)
    return a[0].get("reason") or a[0]["do"] if a else None


R = 102.85


# ---------------------------------------------------------------- rule 1-2: index stop, premium stop
def test_index_stop_and_premium_stop_both_block_the_direction():
    st = trade()
    assert reason(tick(st, 26045.05, "10:30:00", 120.0)) is None  # on the stop, not beyond
    assert reason(tick(st, 26045.10, "10:30:01", 120.0)) == "stop loss" and st["stopped"] == ["PE"]
    st = trade()
    assert st["open"]["premStop"] == 97.5  # 130 x (1 - 25%)
    assert reason(tick(st, 25990.0, "10:30:00", 97.55)) is None
    assert reason(tick(st, 25990.0, "10:30:01", 97.5)) == "premium stop" and st["stopped"] == ["PE"]


# ---------------------------------------------------------------- rule 3, 11: size
@pytest.mark.parametrize("delta, stop_pts, price, day_net, lots", [
    (0.6, 102.85, 130.0, 0.0, 2),      # 65 x min(61.71, 32.5) = 2,112.50 -> floor(5000 / 2112.5) = 2
    (0.6, 102.85, 200.0, 0.0, 1),      # 65 x min(61.71, 50.0) = 3,250 -> 1
    (0.6, 150.00, 400.0, 0.0, 0),      # 65 x min(90, 100) = 5,850 -> 0: no entry
    (0.6, 102.85, 130.0, 8000.0, 1),   # a good day: half the risk, 2,500 / 2,112.5 -> 1
    (0.6, 102.85, 130.0, 7999.0, 2),
])
def test_risk_based_size(delta, stop_pts, price, day_net, lots):
    got, text = L.size_lots(S, 65, delta, stop_pts, price, day_net)
    assert got == lots and "est. loss per lot" in text and f"= {lots}" in text
    assert ("half risk" in text) == (day_net >= 8000)


# ---------------------------------------------------------------- rule 4: no averaging; pyramiding within the risk
def _candle(st, low, close, ltp=130.0):
    c = {"now": at("10:30:00"), "candle": {"open": close, "high": close + 5, "low": low, "close": close},
         "spot": close, "st": {"value": 25960.0, "up": False}, "vwap": 25965.0, "optionLtp": ltp, "delta": 0.6,
         "lotSize": 65}
    d = {"side": "PE", "sentiment": "Bearish", "reason": ""}
    return L._maybe_add(st, c, d, S, "Supertrend", st["open"]["swing"])


def test_no_averaging_and_pyramiding_needs_the_nearest_stop_within_the_risk():
    st = trade()
    assert _candle(st, 25955.0, 25950.0) == []  # against me (index above the entry): averaging is off
    st = trade(lots=2, avg=130.0)
    st["open"]["swing"] = True
    out = _candle(st, 25900.0, 25895.0, ltp=160.0)  # in favour after a new swing low: pyramiding +1
    # index stop 150 pts away: (avg after 140 - max(0.05, 160 - 0.6 x 150)) x 195 = 13,650; premium stop: 140 x 25% x 195
    # = 6,825 -> the nearest (6,825) is still over 5,000: skipped
    assert out and out[0]["kind"] == "skip" and "6,825" in out[0]["message"] and "(> 5,000)" in out[0]["message"]
    st = trade(lots=1, avg=60.0)
    st["open"]["swing"] = True
    out = _candle(st, 25900.0, 25895.0, ltp=70.0)  # 1 lot: premium-stop loss (65 x 1 x 60 + 65 x 70) / 2 ... within
    assert [o["kind"] for o in out if o["type"] == "event"] == ["add"]


# ---------------------------------------------------------------- rule 5: the ladder
def test_breakeven_at_075r_then_the_index_stop_locks_and_never_loosens():
    st = trade()
    o = st["open"]
    assert not [e for e in tick(st, 25942.20 - 0.74 * R, "10:40:00", 150.0) if e.get("kind") == "stopMove"]
    out = tick(st, 25942.20 - 0.76 * R, "10:41:00", 150.0)
    assert o["lockStep"] == 1 and any("breakeven" in e["message"] for e in out if e["type"] == "event")
    assert o["stop"]["price"] == 26045.05  # breakeven is the option average, not the index stop
    tick(st, 25942.20 - 1.51 * R, "10:50:00", 190.0)  # 1.5R: also the 1R partial
    L.on_partial_filled(st, o["partialPending"], 190.0, (190.0 - 130.0) * 65)
    assert o["lockStep"] == 2 and o["stop"]["price"] == round(25942.20 - 0.5 * R, 2) and o["stopKind"] == "lock"
    tick(st, 25942.20 - 2.01 * R, "11:00:00", 220.0)
    assert o["lockStep"] == 3 and o["stop"]["price"] == round(25942.20 - 1.0 * R, 2)
    before = o["stop"]["price"]
    tick(st, 25942.20 - 0.2 * R, "11:05:00", 200.0)  # back up: the stop never moves back
    # (that tick also hits the lock stop: a lock stop exit does not block the direction)
    assert o["stop"]["price"] == before and st["stopped"] == []


def test_a_lock_never_loosens_a_tighter_stop():
    st = trade()
    st["open"]["stop"]["price"] = 25880.0  # a PE's stop sits above the index: 25,880 is tighter than entry - 0.5R (25,890.78)
    out = tick(st, 25942.20 - 1.55 * R, "10:50:00", 190.0)
    assert st["open"]["stop"]["price"] == 25880.0
    assert any("stays 25,880" in e["message"] for e in out if e["type"] == "event")


def test_breakeven_exit_does_not_block_the_direction():
    st = trade()
    tick(st, 25942.20 - 0.8 * R, "10:41:00", 150.0)
    assert reason(tick(st, 25930.0, "10:45:00", 130.05)) is None
    assert reason(tick(st, 25935.0, "10:46:00", 130.0)) == "breakeven" and st["stopped"] == []


# ---------------------------------------------------------------- rule 6: the first partial
def test_partial_at_1r_when_it_comes_before_the_first_level():
    st = trade()  # S1 25,800 is 142 pts away; 1R (102.85) comes first at 25,839.35
    assert not acts(tick(st, 25839.40, "11:00:00", 180.0))
    out = tick(st, 25839.30, "11:00:01", 180.0)
    a = acts(out)
    assert a[0]["do"] == "partial" and a[0]["lots"] == 1 and a[0]["level"] == "1R"


def test_partial_at_the_first_level_when_it_comes_first():
    st = trade(targets=(("S1", 25880.0), ("S2", 25700.0)))
    assert not acts(tick(st, 25880.05, "11:00:00", 150.0))
    a = acts(tick(st, 25880.0, "11:00:01", 150.0))
    assert a[0]["do"] == "partial" and a[0]["level"] == "S1"


def test_one_lot_no_partial_the_trail_starts_instead():
    st = trade(lots=1)
    out = tick(st, 25839.30, "11:00:00", 180.0)
    o = st["open"]
    assert not acts(out) and o["trailOn"] and o["trailHigh"] == 180.0 and o["partialPoint"]
    assert reason(tick(st, 25840.0, "11:01:00", 144.05)) is None  # 180 x 0.8 = 144
    assert reason(tick(st, 25845.0, "11:02:00", 144.0)) == "premium trail" and st["stopped"] == []


# ---------------------------------------------------------------- rule 7: the runner
def _after_partial(price=200.0, **kw):
    st = trade(**kw)
    tick(st, 25839.30, "11:00:00", price)
    L.on_partial_filled(st, st["open"]["partialPending"], price, (price - 130.0) * 65)
    return st


def test_final_target_second_level_or_25r_whichever_first():
    st = _after_partial()
    assert reason(tick(st, 25700.05, "12:00:00", 260.0)) is None
    assert reason(tick(st, 25700.0, "12:00:01", 260.0)) == "final target"  # S2 before 2.5R (25,685.08)
    st = _after_partial(targets=(("S1", 25800.0),))  # one level: 2.5R
    assert reason(tick(st, 25685.10, "12:00:00", 260.0)) is None
    assert reason(tick(st, 25685.0, "12:00:01", 260.0)) == "final target" and st["stopped"] == []


def test_premium_trail_after_the_partial():
    st = _after_partial(price=200.0)
    assert st["open"]["trailHigh"] == 200.0
    tick(st, 25830.0, "11:10:00", 230.0)
    assert st["open"]["trailHigh"] == 230.0
    assert reason(tick(st, 25835.0, "11:11:00", 184.05)) is None  # 230 x 0.8 = 184
    assert reason(tick(st, 25836.0, "11:12:00", 184.0)) == "premium trail"


# ---------------------------------------------------------------- rule 8: time stop
def test_time_stop_45_min_without_half_r():
    st = trade()
    assert st["open"]["timeStopAt"] == "11:03:10"
    assert reason(tick(st, 25900.0, "11:03:09", 135.0)) is None  # 42 pts < 0.5R (51.4)
    assert reason(tick(st, 25900.0, "11:03:10", 135.0)) == "time stop" and st["stopped"] == []
    st = trade()
    tick(st, 25942.20 - 0.51 * R, "10:40:00", 150.0)  # reached 0.5R once: no time stop later
    assert reason(tick(st, 25935.0, "11:30:00", 131.0)) is None


# ---------------------------------------------------------------- rules 9-10: day / week stops (logic side)
def test_day_stop_exits_and_halts_once():
    st = trade()
    out = L.day_stop(st, 25990.0, -6000.0, 6000.0)
    assert reason(out) == "day stop" and st["dayHalt"] and st["stopped"] == []
    assert L.day_stop(st, 25990.0, -7000.0, 6000.0) == []
    c = {"now": at("11:00:00"), "dayPnl": -6000.0, "capital": T.CAPITAL}
    assert L.entry_gate(st, "CE", c, S).startswith("day stop")
    st2 = L.new_state(DAY)
    st2["weekHalt"] = "week stop: net since Monday -10,001"
    assert L.entry_gate(st2, "CE", {**c, "dayPnl": 0.0}, S).startswith("week stop")


def test_square_off():
    st = trade()
    assert reason(tick(st, 25900.0, "15:15:00", 150.0)) == "square-off"


# ---------------------------------------------------------------- the 2026-12-14 PE trade (spec numbers)
def test_the_14_dec_pe_trade_under_the_new_rules():
    """Entry 10:18 at 25,942.20, stop 26,045.05 (R 102.85), 2 lots @ 130, S1 25,800, S2 25,700. The minutes after the
    entry (fixture: NIFTY + the 26000 PE, 1-minute O / extremes / C) through the tight rules; fills at the option price."""
    with open(os.path.join(SCEN, f"toi_{DAY}.json"), encoding="utf-8") as f:
        px = json.load(f)
    pe = {c["time"]: c for c in px["options"]["26000-PE"]}
    st = trade()
    log = []
    for c in px["index"]:
        t0 = datetime.fromtimestamp(c["time"], IST)
        if t0.date().isoformat() != DAY or t0 < at("10:19:00") or st["open"] is None:
            continue
        p = pe[c["time"]]
        up = c["close"] >= c["open"]
        pts = [("open", "open", 0), ("low" if up else "high", "high" if up else "low", 20),
               ("high" if up else "low", "low" if up else "high", 35), ("close", "close", 50)]
        for fi, fo, sec in pts:
            out = L.on_tick(st, c[fi], t0 + timedelta(seconds=sec), S, p[fo])
            for e in out:
                if e["type"] == "event":
                    log.append((f"{t0 + timedelta(seconds=sec):%H:%M}", e["kind"], e["message"]))
            for a in acts(out):
                if a["do"] == "partial":
                    L.on_partial_filled(st, a["lots"], p[fo], round((p[fo] - 130.0) * a["lots"] * 65, 2))
                elif a["do"] == "exit":
                    o = st["open"]
                    pnl = round(o.get("booked", 0.0) + (p[fo] - 130.0) * o["lots"] * 65, 2)
                    log.append((f"{t0 + timedelta(seconds=sec):%H:%M}", "closed", f"{a['reason']} @ {p[fo]} P&L {pnl}"))
                    L.on_exited(st, c[fi], pnl, t0)
            if st["open"] is None:
                break
    print("\n".join(f"{t} {k:9} {m}" for t, k, m in log))
    # 11:32 breakeven armed (0.75R = 77.1 pts) · 12:05 half sold at 1R (25,839.35 comes before S1 25,800) · 12:30 the
    # premium trail (20% off the 240 high) sells the last lot - before the classic algo's 12:33 Supertrend exit
    assert [(t, k) for t, k, _ in log] == [("11:32", "stopMove"), ("12:05", "partial"), ("12:30", "exit"), ("12:30", "closed")]
    assert "1R in favour" in log[1][2] and log[2][2].startswith("Premium trail: option 180.6 <= 240 high")
    assert st["closed"][0]["pnl"] == 8619.0  # 1 lot @ 211.95 (partial) + 1 lot @ 180.60, entry 130, lot 65
    assert st["closed"][0]["pnl"] > 0 and st["stopped"] == []


# ---------------------------------------------------------------- the service: replay, config-only profile, limits
def tight(**kw):
    return ToiAlgoService(**kw, config=T)


def test_the_tight_profile_replays_14_dec_and_the_classic_golden_is_untouched():
    r = Replay(DAY, make=tight).run()
    try:
        ev = [(e["type"], e["message"]) for e in r.events() if e["type"] not in ("noTrade", "clear", "skip")]
        assert any(t == "info" and m.startswith("Size: est. loss per lot") and m.endswith("= 2") for t, m in ev)
        assert [t for t, _ in ev if t in ("entry", "partial", "exit")] == ["entry", "partial", "exit"]
        assert next(m for t, m in ev if t == "exit").startswith("Premium trail")
        assert r.svc.state["closed"][0]["pnl"] > 0 and r.svc.broker.account["name"] == T.ACCOUNT_NAME
    finally:
        r.close()


def test_exit_profile_is_config_only():
    r = Replay(DAY, make=tight)
    try:
        assert r.svc.settings()["exitProfile"] == "tight"
        with pytest.raises(ValueError, match="unknown setting"):
            r.svc.set_settings({"exitProfile": "classic"})
        import algo_adapters
        assert "exitProfile" not in {f["key"] for f in algo_adapters.toi_tight_fields()}
        assert "exitProfile" not in T.DEFAULTS
    finally:
        r.close()


def test_week_stop_halts_entries_and_survives_a_restart():
    r = Replay(DAY, make=tight)
    try:
        r.svc.week_net = lambda now: -10000.0
        r.run(until="10:30")
        assert r.svc.state["trades"] == 0 and r.svc.state["weekHalt"].startswith("week stop")
        assert any(e["type"] == "halt" for e in r.events())
        assert any("no entry: week stop" in e["message"] for e in r.events() if e["type"] == "skip")
        saved = r.toi.state(DAY)
        assert saved["weekHalt"]  # kept in the stored state: a restart resumes halted
    finally:
        r.close()


def test_day_stop_exits_only_this_algos_account():
    """Both profiles on one replay of 14-Dec: the tight account's day stop fires (limit lowered so the 10:18 trade's
    dip hits it); the classic algo's trade in its own account is untouched."""
    r = Replay(DAY, make=tight, settings={"dayLossExit": 300.0})
    classic = Replay(DAY, store=r.store)  # one paper store: both algos' accounts side by side
    try:
        r.run(until="10:40")
        classic.run(until="10:40")
        assert r.svc.state["dayHalt"] and r.svc.state["open"] is None
        assert r.svc.state["closed"][0]["exitAt"] and r.svc.state["stopped"] == []
        assert classic.svc.state["open"] is not None and classic.svc.broker.open_qty(classic.svc.state["open"]["securityId"]) > 0
        assert r.svc.broker.account["id"] != classic.svc.broker.account["id"]
        names = {a["id"]: a["name"] for a in r.store.accounts()}
        assert names[r.svc.broker.account["id"]] == T.ACCOUNT_NAME and names[classic.svc.broker.account["id"]] == "Trending OI Algo"
        sold = [o for o in r.store.orders(classic.svc.broker.account["id"], DAY) if o["side"] == "SELL"]
        assert not sold  # the classic account never sold anything
    finally:
        r.close()
        classic.close()


def test_restart_keeps_the_new_fields_and_the_halts():
    r = Replay(DAY, make=tight).run(until="11:40")
    try:
        o = r.svc.state["open"]
        assert o["lockStep"] == 1 and o["premStop"] and o["timeStopAt"] and o["timeOk"]
        saved = r.toi.state(DAY)
        again = ToiAlgoService(store=r.store, toi_store=r.toi, paper=r.svc.paper, instruments=r.inst, data=r.svc.data,
                               clock=lambda: r.now, mode="paper", holidays=set(), config=T)
        again.tick(r.now)
        o2 = again.state["open"]
        for k in ("profile", "tight", "lockStep", "stopKind", "mfe", "premStop", "trailOn", "trailHigh", "timeStopAt", "timeOk"):
            assert o2[k] == saved["open"][k]
    finally:
        r.close()


def test_routes_status_shows_the_tight_exits_and_refuse_the_profile():
    import shutil
    import tempfile

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import algo_adapters
    import algos_api
    import toi_algo_api
    from store import PaperJsonStore
    from test_algo_service import signed_in
    tmp = tempfile.mkdtemp()
    store = PaperJsonStore(tmp)
    store.create_strategy(1, T.STRATEGY_NAME, "", T.CAPITAL, "algo", at("09:00:00"), account_name=T.ACCOUNT_NAME)
    r = Replay(DAY, make=tight, store=store).run(until="11:40")
    try:
        app = signed_in(FastAPI(), None)
        toi_algo_api.register(app, r.svc, prefix="/api/toi-tight")
        algos_api.register(app, {T.SLUG: algo_adapters.ToiTightAdapter(r.svc)})
        c = TestClient(app)
        st = c.get("/api/toi-tight/status").json()
        tt = st["tight"]
        assert st["open"]["next"].startswith("half out at 1R") and st["meta"]["capital"] == T.CAPITAL
        assert {x["kind"] for x in tt["stops"]} == {"index", "premium", "breakeven"} and tt["nearest"] in ("premium", "breakeven", "index")
        assert tt["lots"] == 2 and tt["r"] > 100 and tt["timeStopAt"] is None  # 0.5R reached: no time stop pending
        assert tt["day"]["limit"] == 6000.0 and tt["week"]["limit"] == 10000.0 and tt["week"]["net"] is not None
        assert c.put("/api/toi-tight/settings", json={"exitProfile": "classic"}).status_code == 400
        assert c.put("/api/toi-tight/settings", json={"averagingEnabled": 1}).status_code == 400
        assert c.put("/api/toi-tight/settings", json={"premiumStopPct": 30}).status_code == 200
        fields = c.get(f"/api/algos/{T.SLUG}/settings").json()
        keys = {f["key"] for g in fields.get("groups", []) for f in g.get("fields", [])} or {
            f["key"] for f in fields.get("fields", [])}
        assert "exitProfile" not in keys and "premiumStopPct" in keys and "breakevenAtR" not in keys
        bad = c.put(f"/api/algos/{T.SLUG}/settings", json={"lock1AtR": 0.5})
        assert bad.status_code == 400 and "Ladder" in bad.json()["detail"]  # breakeven 0.75R < lock 1 < lock 2
        assert c.put(f"/api/algos/{T.SLUG}/settings", json={"exitProfile": "classic"}).status_code == 400
        ok = c.put(f"/api/algos/{T.SLUG}/settings", json={"timeStopMin": 40})
        assert ok.status_code == 200 and r.svc.settings()["timeStopMin"] == 40
    finally:
        r.close()
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- settings: off paths, the stop cap, skip instead of size-down
def test_premium_stop_0_is_off():
    st = trade(premiumStopPct=0)
    assert st["open"]["premStop"] is None
    assert reason(tick(st, 25990.0, "10:30:00", 1.0)) is None  # the option collapses: no premium exit
    lots, text = L.size_lots({**S, "premiumStopPct": 0}, 65, 0.6, 102.85, 130.0, 0.0)
    assert "premium stop off" in text and lots == 1  # 65 x 0.6 x 102.85 = 4,011.15 per lot -> 1
    assert L.premium_stop_loss(st["open"], 140.0, 1, 65) == float("inf")  # adds: the index stop alone counts


def test_time_stop_0_is_off():
    st = trade(timeStopMin=0)
    assert st["open"]["timeStopAt"] is None
    assert reason(tick(st, 25935.0, "14:00:00", 131.0)) is None  # never 0.5R in favour, hours later: no time stop


def test_skip_instead_of_size_down():
    lots, text = L.size_lots({**S, "riskSkipNotSizeDown": True}, 65, 0.6, 102.85, 200.0, 0.0)
    assert lots == 0 and "skipped (no size-down)" in text  # 2 lots don't fit: skipped, not 1 lot
    lots, _ = L.size_lots({**S, "riskSkipNotSizeDown": True}, 65, 0.6, 102.85, 130.0, 0.0)
    assert lots == 2  # 2 lots fit: taken as usual
    assert L.size_lots(S, 65, 0.6, 102.85, 200.0, 0.0)[0] == 1  # default: size down


def test_max_stop_pts_caps_the_index_stop_and_0_is_no_cap():
    capped = Replay(DAY, make=tight, settings={"maxStopPts": 50.0}).run(until="10:20")
    plain = Replay(DAY, make=tight).run(until="10:20")
    try:
        o, p = capped.svc.state["open"], plain.svc.state["open"]
        assert o["stop"]["price"] == round(o["entrySpot"] + 50.0, 2) and o["risk"] == 50.0  # PE: entry + 50, nearer than the day high
        assert p["stop"]["price"] > o["stop"]["price"] and p["risk"] > 100  # no cap: the day high (104 pts away)
        assert any("capped at 50 pts; day high" in e["message"] for e in capped.events() if e["type"] == "entry")
        assert o["initialStop"] == o["stop"]["price"] and o["stopKind"] == "index"  # the capped stop is the index stop
    finally:
        capped.close()
        plain.close()


def test_the_new_settings_are_fields_and_accept_0():
    import algo_adapters
    from algo_settings import check
    fields = {f["key"]: f for f in algo_adapters.toi_tight_fields()}
    assert fields["riskSkipNotSizeDown"]["kind"] == "bool" and fields["maxStopPts"]["default"] == 0.0
    assert check(algo_adapters.toi_tight_fields(), {"premiumStopPct": 0, "timeStopMin": 0, "maxStopPts": 64.1,
                                                    "riskSkipNotSizeDown": True}) == {
        "premiumStopPct": 0, "timeStopMin": 0, "maxStopPts": 64.1, "riskSkipNotSizeDown": True}
    assert (T.DEFAULTS["premiumStopPct"], T.DEFAULTS["timeStopMin"], T.DEFAULTS["maxStopPts"],
            T.DEFAULTS["riskSkipNotSizeDown"]) == (25.0, 45, 0.0, False)  # defaults unchanged
