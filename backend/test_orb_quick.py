"""ORB Quick (docs/strategies/orb-quick.md): the rules (orb_quick_logic.py) and the runner (orb_quick_service.py) on the
real paper engine with fakes (feed, chain, history): OR lock, breakout CE / PE, premium target / stop on ticks, the
reversal after a stop, max 2 trades, 1 ITM, 4 lots in one order each way, 15:25, liquidity, stale feed, day loss, kill
switch, restart catch-up, records, settings, and no path to a real order. No real Dhan calls."""
import ast
import os
import shutil
import tempfile
from datetime import datetime, time, timedelta

import pytest

import orb_quick_config as cfg
import orb_quick_logic as L
from orb_quick_logic import replay_day
from orb_quick_service import OrbQuickService
from orb_service import OrbData
from orb_store import MemoryOrbStore
from paper_api import PaperService
from store import IST, PaperJsonStore
from test_orb_service import DAY, EXP, Clock, Instruments, Market, at, books, index, sid
from test_paper_api import FakeFeed

HERE = os.path.dirname(os.path.abspath(__file__))
S = cfg.merged()
LOT = 65


def epoch(hm):
    return int(at(hm).timestamp())


def candle(hm, o, h, lo, c):
    return {"time": epoch(hm), "open": o, "high": h, "low": lo, "close": c}


# ---------------------------------------------------------------- the rules alone
def run_or(state, hi=24050, lo=23950):
    """09:15-09:29: OR high 24,050, low 23,950. Returns the events."""
    out = L.on_minute(state, candle("09:15", 24000, hi, lo, 24000), S, {"live": True})
    for m in range(16, 30):
        out += L.on_minute(state, candle(f"09:{m}", 24000, 24010, 23990, 24000), S, {"live": True})
    return out


def acts(out):
    return [a for a in out if a["type"] == "action"]


def fill(state, price=120.0):
    o = state["open"]
    return L.on_filled(state, 24000.0, 1, price, o["lots"] * LOT, f"NIFTY 24,000 {o['side']}")


def test_or_locks_with_the_0929_candle_and_0930_is_the_first_signal_candle():
    st = L.new_state(DAY, S)
    out = run_or(st)
    assert st["or"] == {"minutes": 15, "high": 24050, "low": 23950, "done": True}
    assert [e["message"] for e in out if e["kind"] == "or"] == [
        "15m OR locked with the 09:29 candle: high 24,050, low 23,950, size 100 pts"]
    st2 = L.new_state(DAY, S)  # the 09:29 candle closes beyond the range it makes: not a signal
    L.on_minute(st2, candle("09:15", 24000, 24050, 23950, 24000), S, {"live": True})
    for m in range(16, 29):
        L.on_minute(st2, candle(f"09:{m}", 24000, 24010, 23990, 24000), S, {"live": True})
    assert not acts(L.on_minute(st2, candle("09:29", 24000, 24080, 23990, 24070), S, {"live": True}))
    a = acts(L.on_minute(st2, candle("09:30", 24070, 24090, 24060, 24085), S, {"live": True}))
    assert a and a[0]["side"] == "CE"  # 09:30 is the first signal candle


@pytest.mark.parametrize("close, side", [(24060, "CE"), (23940, "PE")])
def test_breakout_side_and_target_ends_the_day(close, side):
    st = L.new_state(DAY, S)
    run_or(st)
    (a,) = acts(L.on_minute(st, candle("09:42", 24000, 24070, 23930, close), S, {"live": True}))
    assert (a["trade"], a["side"], a["lots"], a["offset"]) == ("breakout", side, 4, 1)
    fill(st, 120.0)
    assert (st["open"]["target"], st["open"]["stop"]) == (140.0, 110.0)
    assert L.on_tick(st, 139.95, at("09:50")) == [] and st["open"]["best"] == 139.95
    out = L.on_tick(st, 140.0, at("09:51"))
    assert acts(out)[0]["reason"] == "target"
    L.on_exited(st, close + 10, 139.95, 0, 0, at("09:51"), "target", "", S)
    assert st["slots"]["reversal"]["status"] == "done" and "target" in st["slots"]["reversal"]["reason"]
    assert not acts(L.on_minute(st, candle("10:00", 24000, 24100, 24000, 24090), S, {"live": True}))  # breaks again: ignored
    assert not acts(L.on_minute(st, candle("10:01", 24000, 24000, 23900, 23900), S, {"live": True}))


def test_breakout_stop_then_close_back_inside_buys_the_opposite_then_done():
    st = L.new_state(DAY, S)
    run_or(st)
    L.on_minute(st, candle("09:42", 24000, 24070, 24000, 24060), S, {"live": True})
    fill(st, 120.0)
    assert acts(L.on_tick(st, 110.0, at("09:44", 20)))[0]["reason"] == "stop"
    L.on_exited(st, 24030, 109.95, -655.0, 40.0, at("09:44", 20), "stop", "", S)
    assert st["slots"]["reversal"]["status"] == "armed"
    # the 09:43 candle closed (09:44:00) before the stop: it can't be the reversal candle, even inside
    assert not acts(L.on_minute(st, candle("09:43", 24060, 24060, 24020, 24030), S, {"live": True}))
    # the 09:44 candle (during which the stop hit) closes inside: it counts
    (a,) = acts(L.on_minute(st, candle("09:44", 24030, 24040, 24000, 24010), S, {"live": True}))
    assert (a["trade"], a["side"]) == ("reversal", "PE")
    fill(st, 100.0)
    L.on_tick(st, 90.0, at("09:50"))
    L.on_exited(st, 24040, 89.95, -650.0, 40.0, at("09:50"), "stop", "", S)
    assert st["trades"] == 2 and all(sl["status"] == "done" for sl in st["slots"].values())
    assert not acts(L.on_minute(st, candle("10:00", 24000, 24000, 23900, 23990), S, {"live": True}))


def test_stop_but_never_back_inside_means_no_second_trade():
    st = L.new_state(DAY, S)
    run_or(st)
    L.on_minute(st, candle("09:42", 24000, 24070, 24000, 24060), S, {"live": True})
    fill(st, 120.0)
    L.on_tick(st, 110.0, at("09:43", 30))
    L.on_exited(st, 24060, 109.95, -650.0, 40.0, at("09:43", 30), "stop", "", S)
    for hm, c in (("09:43", 24070), ("09:44", 24080), ("09:45", 23900)):  # above, above, straight below: none inside
        assert not acts(L.on_minute(st, candle(hm, c, c, c, c), S, {"live": True}))
    L.square_off(st, 23900, at("15:25"), S)
    assert st["trades"] == 1 and st["slots"]["reversal"]["status"] == "done"


def test_max_trades_one_means_no_reversal():
    s = {**S, "maxTrades": 1}
    st = L.new_state(DAY, s)
    run_or(st)
    L.on_minute(st, candle("09:42", 24000, 24070, 24000, 24060), s, {"live": True})
    fill(st, 120.0)
    L.on_tick(st, 110.0, at("09:43", 30))
    L.on_exited(st, 24060, 109.95, -650.0, 40.0, at("09:43", 30), "stop", "", s)
    assert st["slots"]["reversal"]["status"] == "done"
    assert not acts(L.on_minute(st, candle("09:44", 24000, 24000, 24000, 24000), s, {"live": True}))


def test_strike_selection_1_itm():
    ks = [25600, 25650, 25700, 25750, 25800]
    assert L.strike_for(ks, 25696, "CE", 1) == (25700, 25650)
    assert L.strike_for(ks, 25696, "PE", 1) == (25700, 25750)
    assert L.strike_for(ks, 25696, "CE", 0) == (25700, 25700)
    assert L.strike_for(ks, 25725, "PE", 1) == (25700, 25750)  # a tie goes to the lower strike
    assert L.strike_for(ks, 25610, "CE", 1) == (25600, None)


def test_skips_end_the_day():
    for ctx, words in (({"live": False}, "missed"), ({"live": True, "stale": True}, "stale"),
                       ({"live": True, "dayPnl": -10000.0, "capital": cfg.CAPITAL}, "day loss")):
        st = L.new_state(DAY, S)
        run_or(st)
        out = L.on_minute(st, candle("09:42", 24000, 24070, 24000, 24060), S, ctx)
        assert not acts(out) and words in st["slots"]["breakout"]["reason"]
        assert st["slots"]["reversal"]["status"] == "done" and st["trades"] == 0


# ---------------------------------------------------------------- the runner on the paper engine
QOPTS = {sid(k, side): p for k, side, p in ((24000, "CE", 120.0), (24000, "PE", 110.0), (23950, "CE", 150.0),
                                              (24050, "PE", 140.0), (24050, "CE", 95.0), (23950, "PE", 80.0),
                                              (23900, "CE", 180.0), (24100, "PE", 170.0))}


def make(store, qs, paper, market, clock, mode="paper"):
    data = OrbData(expiries=lambda: [DAY, EXP, "2026-11-24"], chain=market.chain, intraday=lambda: list(market.history),
                   token_expired=lambda: False)
    return OrbQuickService(store, qs, paper, Instruments(), data, clock, mode=mode)


@pytest.fixture
def env():
    tmp = tempfile.mkdtemp()
    clock = Clock()
    clock.now = at("09:14")
    store = PaperJsonStore(tmp)
    store.create_strategy(1, cfg.STRATEGY_NAME, "", cfg.CAPITAL, "algo", clock(), account_name=cfg.ACCOUNT_NAME)
    paper = PaperService(store, FakeFeed(), Instruments(), clock=clock)
    market, qs = Market(), MemoryOrbStore()
    svc = make(store, qs, paper, market, clock)
    yield svc, paper, clock, store, qs, market
    shutil.rmtree(tmp, ignore_errors=True)


def minute(svc, paper, clock, hm, o, h, lo, c, opts=QOPTS):
    s = at(hm)
    for i, px in enumerate((o, h, lo, c)):
        index(paper, clock, s + timedelta(seconds=5 + 12 * i), px)
    books(paper, opts)
    clock.now = s + timedelta(minutes=1, seconds=3)
    svc.tick(clock.now)


def morning(svc, paper, clock):
    """09:15-09:29 live: OR 23,950-24,050 (locked by the 09:29 candle)."""
    svc.tick(at("09:14", 30))
    minute(svc, paper, clock, "09:15", 24000, 24050, 23950, 24000)
    for m in range(16, 30):
        minute(svc, paper, clock, f"09:{m}", 24000, 24005, 23995, 24000)


def premium(paper, clock, hm, s, security, ltp):
    clock.now = at(hm, s)
    books(paper, {security: ltp})


def acc_orders(store):
    return store.orders(store.active_account(cfg.ACCOUNT_NAME)["id"], DAY)


def events(qs, typ=None):
    return [e for e in qs.events(DAY) if typ is None or e["type"] == typ]


CE24000, PE24000, PE24050 = sid(24000, "CE"), sid(24000, "PE"), sid(24050, "PE")


def test_breakout_ce_target_on_a_tick_4_lots_in_and_out_then_done(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    assert svc.state["or"]["done"] and svc.state["or"]["high"] == 24050
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)  # spot 24,060: ATM 24,050, 1 ITM CE 24,000
    o = svc.state["open"]
    assert (o["strike"], o["side"], o["lots"], o["qty"], o["entryPrice"]) == (24000.0, "CE", 4, 260, 120.05)
    assert (o["target"], o["stop"]) == (140.05, 110.05)
    (buy,) = acc_orders(store)
    assert (buy["side"], buy["qty"], buy["lots"], buy["setup"]) == ("BUY", 260, 4, "ORB Quick breakout")
    premium(paper, clock, "09:33", 10, CE24000, 135.0)
    assert svc.state["open"]["best"] == 135.0
    premium(paper, clock, "09:33", 40, CE24000, 140.10)  # LTP over the target, mid-candle: sells at once at the bid
    (t,) = svc.state["closed"]
    assert (t["exitReason"], t["exitPrice"], t["premiumPts"], t["best"]) == ("target", 140.05, 20.0, 140.10)
    assert t["pnl"] == round(20.0 * 260, 2) and t["charges"] > 0 and t["net"] == round(t["pnl"] - t["charges"], 2)
    assert (t["entrySpot"], t["trade"], t["option"]) == (24060, "breakout", f"NIFTY 24,000 CE ({EXP})")
    sell = acc_orders(store)[-1]
    assert (sell["side"], sell["qty"]) == ("SELL", 260)  # all 4 lots together
    minute(svc, paper, clock, "09:40", 24060, 24090, 24060, 24080)  # breaks above again: done for the day
    assert svc.state["open"] is None and svc.state["trades"] == 1 and len(acc_orders(store)) == 2


def test_breakout_pe_target(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 23960, 23960, 23930, 23940)  # spot 23,940: ATM 23,950, 1 ITM PE 24,000
    o = svc.state["open"]
    assert (o["strike"], o["side"], o["entryPrice"]) == (24000.0, "PE", 110.05)
    premium(paper, clock, "09:35", 0, PE24000, 130.05)
    assert svc.state["closed"][0]["exitReason"] == "target" and svc.state["slots"]["reversal"]["status"] == "done"


def test_breakout_stop_then_back_inside_buys_pe_then_done(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    premium(paper, clock, "09:32", 20, CE24000, 110.0)  # stop 110.05: sold at the bid 109.95
    t1 = svc.state["closed"][0]
    assert (t1["exitReason"], t1["exitPrice"]) == ("stop", 109.95) and svc.state["slots"]["reversal"]["status"] == "armed"
    minute(svc, paper, clock, "09:32", 24060, 24060, 23995, 24000)  # the stop's candle closes inside: buy PE
    o = svc.state["open"]
    assert (o["trade"], o["side"], o["strike"]) == ("reversal", "PE", 24050.0)  # spot 24,000: ATM 24,000, 1 ITM PE 24,050
    premium(paper, clock, "09:40", 0, PE24050, 130.0)  # stop 130.05
    assert [t["exitReason"] for t in svc.state["closed"]] == ["stop", "stop"] and svc.state["trades"] == 2
    minute(svc, paper, clock, "09:41", 24000, 24070, 24000, 24060)
    assert svc.state["open"] is None and len(acc_orders(store)) == 4
    assert any(e["message"].startswith("Done for the day: the reversal closed") for e in events(qs))


def test_square_off_at_1525(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    assert svc.broker.engine.square_off_at == time(15, 25)
    books(paper, {CE24000: 125.0})
    index(paper, clock, at("15:24", 50), 24100)
    clock.now = at("15:25", 1)
    svc.tick(clock.now)
    (t,) = svc.state["closed"]
    assert (t["exitReason"], t["exitAt"], t["exitPrice"], t["exitSpot"]) == ("15:25", "15:25", 124.95, 24100)
    assert svc.broker.open_qty(CE24000) == 0


def test_not_liquid_stale_day_loss_and_kill_switch_skip(env):
    svc, paper, clock, store, qs, market = env
    market.dead.add((24000, "CE"))
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    b = svc.state["slots"]["breakout"]
    assert b["status"] == "skipped" and "1 ITM 24,000 CE not liquid: no trades today" in b["reason"]
    assert svc.state["slots"]["reversal"]["status"] == "done" and acc_orders(store) == []


def test_stale_feed_skips(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    c = candle("09:33", 24040, 24065, 24040, 24060)  # a candle with no tick for 3 minutes: the feed is stale
    svc.minutes[c["time"]] = c
    clock.now = at("09:34", 3)
    svc.tick(clock.now)
    assert svc.stale and "stale" in svc.state["slots"]["breakout"]["reason"] and acc_orders(store) == []


def test_day_loss_and_kill_switch_skip(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    svc.broker.day_pnl = lambda: -10000.0
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    assert "day loss" in svc.state["slots"]["breakout"]["reason"]
    svc2_state = L.new_state(DAY, S)
    svc2_state["halted"] = True
    run_or(svc2_state)
    L.on_minute(svc2_state, candle("09:42", 24000, 24070, 24000, 24060), S, {"live": True})
    assert "kill switch" in svc2_state["slots"]["breakout"]["reason"]


def test_kill_switch_exit_all_sells_and_ends_the_day(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    svc.stop(exit_all=True, who="naveen")
    assert svc.state["closed"][0]["exitReason"] == "kill switch" and svc.broker.open_qty(CE24000) == 0
    assert svc.state["slots"]["reversal"]["status"] == "done"


def test_restart_misses_old_signals_and_restores_an_open_trade(env):
    svc, paper, clock, store, qs, market = env
    morning(svc, paper, clock)
    hist = [dict(c) for _t, c in sorted(svc.minutes.items())]
    hist.append(candle("09:30", 24000, 24070, 24000, 24060))  # a breakout while the algo was down
    paper.listeners.remove(svc.on_packet)
    market.history = hist
    fresh = make(store, MemoryOrbStore(), paper, market, clock)
    clock.now = at("09:35", 10)
    fresh.tick(clock.now)
    assert fresh.state["or"]["done"] and "missed" in fresh.state["slots"]["breakout"]["reason"] and acc_orders(store) == []
    # an open trade survives a restart and its exits are checked again
    paper.listeners.remove(fresh.on_packet)
    qs2 = MemoryOrbStore()
    live = make(store, qs2, paper, market, clock)
    market.history = []
    clock.now = at("09:14")
    morning(live, paper, clock)
    minute(live, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    assert live.state["open"]["securityId"] == CE24000
    market.history = [c for _t, c in sorted(live.minutes.items())]
    paper.listeners.remove(live.on_packet)
    again = make(store, qs2, paper, market, clock)
    clock.now = at("09:33", 5)
    again.tick(clock.now)
    assert again.state["open"]["securityId"] == CE24000 and again.state["trades"] == 1
    assert any(e["message"].startswith("Restarted: resumed today's state (1 trade, open: breakout CE 24,000") for e in qs2.events(DAY))
    premium(paper, clock, "09:34", 0, CE24000, 141.0)
    assert again.state["closed"][0]["exitReason"] == "target"


def test_records_summary_heartbeat_settings(env):
    svc, paper, clock, store, qs, _ = env
    svc.set_settings({"lots": 2, "targetPts": 15.0}, who="naveen")
    assert {h["key"] for h in qs.settings_store.history(cfg.SLUG)} == {"lots", "targetPts"}
    assert any(e["message"].startswith("Setting lots: 4 -> 2 (by naveen)") for e in events(qs, "settings"))
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    o = svc.state["open"]
    assert (o["lots"], o["target"]) == (2, 135.05)
    svc.set_settings({"lots": 3, "targetPts": 30.0})
    assert (svc.state["open"]["lots"], svc.state["open"]["target"]) == (2, 135.05)  # the open trade keeps them
    svc._next_heartbeat = None
    svc._heartbeat(at("09:40"))
    hb = events(qs, "heartbeat")[-1]["message"]
    assert "open breakout CE 24,000: premium 120" in hb and "P&L" in hb
    premium(paper, clock, "09:41", 0, CE24000, 136.0)
    rows = svc.write_summary(at("15:35"))
    br = next(r for r in rows if r["setup"] == "breakout")
    assert (br["trades"], br["wins"], br["premium_points"]) == (1, 1, 15.9)  # sold at the bid 135.95 - entry 120.05 and br["net_pnl"] < br["gross_pnl"]
    assert {r["setup"] for r in qs.summaries(DAY, DAY)} == {"breakout", "reversal"}
    msgs = [e["message"] for e in events(qs) if e.get("setup") == "breakout"]
    assert msgs and not any("Breakout" in m for m in msgs)  # the setup name is not repeated in the message


def test_signals_mode_places_no_orders(env):
    first, paper, clock, store, _qs, market = env
    paper.listeners.remove(first.on_packet)
    svc = make(store, MemoryOrbStore(), paper, market, clock, mode="signals")
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    assert svc.broker is None and svc.state["open"]["strike"] == 24000.0 and acc_orders(store) == []


def test_the_orb_algo_is_untouched():
    import orb_config
    assert orb_config.DEFAULTS["lots"] == 1 and orb_config.SLUG == "orb" and orb_config.ACCOUNT_NAME == "ORB Algo"
    from orb_store import SUM, PgOrbStore
    assert SUM == ("trades", "wins", "losses", "points", "gross_pnl", "charges", "net_pnl")
    assert PgOrbStore.__init__.__defaults__ == ("orb_algo", SUM)
    with pytest.raises(ValueError):
        PgOrbStore(None, prefix="orb_algo; DROP TABLE x")


MODULES = ("orb_quick_config.py", "orb_quick_logic.py", "orb_quick_service.py")
ALLOWED = {"logging", "os", "threading", "datetime", "orb_quick_config", "orb_quick_logic", "orb_service", "algo_logic",
           "algo_service", "candles", "dhan_feed", "holidays", "store", "toi_algo_data"}
ORDER_WORDS = ("/orders", "/super/orders", "/forever", "placeorder", "modify_order", "cancel_order", "/v2/orders", "dhan_client")


def test_cannot_reach_a_real_order_endpoint():
    for name in MODULES:
        src = open(os.path.join(HERE, name), encoding="utf-8").read()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [(node.module or "").split(".")[0]]
            else:
                continue
            assert set(mods) <= ALLOWED, f"{name} imports {mods}"
        low = src.lower()
        for w in ORDER_WORDS:
            assert w not in low, f"{name} mentions {w!r}"


# ---------------------------------------------------------------- the 5-point breakout buffer (ADR 0017)
def infos(out):
    return [e["message"] for e in out if e["type"] == "event" and e["kind"] == "info"]


@pytest.mark.parametrize("pts", [1, 2, 3, 4])
def test_a_close_1_to_4_points_above_is_not_a_breakout_then_5_plus_is(pts):
    st = L.new_state(DAY, S)
    run_or(st)  # OR high 24,050, low 23,950
    out = L.on_minute(st, candle("09:47", 24040, 24050 + pts, 24040, 24050 + pts), S, {"live": True})
    assert not acts(out) and st["open"] is None and st["slots"]["breakout"]["status"] == "armed"
    assert infos(out) == [f"Not a breakout: the 09:47 candle closed {24050 + pts:,}, only {pts} pts above OR high 24,050, need 5; waiting"]
    out = L.on_minute(st, candle("09:48", 24054, 24058, 24050, 24057.3), S, {"live": True})
    (a,) = acts(out)
    assert a["side"] == "CE" and st["open"]["entryAt"] == "09:49"  # bought at the start of the next candle
    entry = next(e["message"] for e in out if e.get("kind") == "entry")
    assert entry.startswith("The 09:48 candle closed 24,057.3 ≥ OR high 24,050 + 5 → buy CE at the next candle: 4 lots (1 ITM)")


def test_a_wick_beyond_with_a_close_short_of_the_buffer_is_not_a_breakout():
    st = L.new_state(DAY, S)
    run_or(st)
    out = L.on_minute(st, candle("09:47", 24040, 24060, 24040, 24053), S, {"live": True})  # wick +10, close +3
    assert not acts(out) and "only 3 pts above OR high 24,050, need 5" in infos(out)[0]
    out = L.on_minute(st, candle("09:48", 24040, 24062, 24040, 24045), S, {"live": True})  # wick +12, close inside
    assert not acts(out) and "by its wick only, closed 24,045 inside" in infos(out)[0]
    assert st["slots"]["breakout"]["status"] == "armed"


@pytest.mark.parametrize("close, side", [(24055, "CE"), (23945, "PE")])
def test_exactly_the_buffer_is_a_breakout(close, side):
    st = L.new_state(DAY, S)
    run_or(st)
    (a,) = acts(L.on_minute(st, candle("09:47", 24000, max(close, 24000), min(close, 24000), close), S, {"live": True}))
    assert a["side"] == side


def test_pe_needs_a_close_5_below_the_or_low():
    st = L.new_state(DAY, S)
    run_or(st)
    for hm, c in (("09:47", 23949), ("09:48", 23946)):  # 1 and 4 below
        out = L.on_minute(st, candle(hm, 23955, 23955, c, c), S, {"live": True})
        assert not acts(out) and "below OR low 23,950, need 5" in infos(out)[0]
    out = L.on_minute(st, candle("09:49", 23948, 23948, 23940, 23944), S, {"live": True})
    assert acts(out)[0]["side"] == "PE"
    assert any("closed 23,944 ≤ OR low 23,950 − 5 → buy PE at the next candle" in e["message"] for e in out if e["type"] == "event")


def test_reversal_needs_a_close_5_back_inside():
    st = L.new_state(DAY, S)
    run_or(st)
    L.on_minute(st, candle("09:42", 24000, 24070, 24000, 24060), S, {"live": True})
    fill(st, 120.0)
    L.on_tick(st, 110.0, at("09:43", 20))
    L.on_exited(st, 24060, 109.95, -650.0, 40.0, at("09:43", 20), "stop", "", S)
    assert "≤ 24,045 (OR high 24,050 − 5) → buy PE" in st["slots"]["reversal"]["reason"]
    out = L.on_minute(st, candle("09:43", 24060, 24060, 24048, 24048), S, {"live": True})  # 2 pts back inside
    assert not acts(out) and infos(out) == ["Not a reversal: the 09:43 candle closed 24,048, only 2 pts back inside below "
                                           "OR high 24,050, need 5; waiting"]
    out = L.on_minute(st, candle("09:44", 24048, 24048, 24044, 24045), S, {"live": True})  # exactly 5 back inside
    (a,) = acts(out)
    assert (a["trade"], a["side"]) == ("reversal", "PE")


def test_reversal_after_a_pe_stop_needs_a_close_5_above_the_low():
    st = L.new_state(DAY, S)
    run_or(st)
    L.on_minute(st, candle("09:42", 23960, 23960, 23930, 23940), S, {"live": True})
    fill(st, 120.0)
    L.on_tick(st, 110.0, at("09:43", 20))
    L.on_exited(st, 23940, 109.95, -650.0, 40.0, at("09:43", 20), "stop", "", S)
    assert not acts(L.on_minute(st, candle("09:43", 23940, 23953, 23940, 23953), S, {"live": True}))  # 3 inside
    (a,) = acts(L.on_minute(st, candle("09:44", 23953, 23956, 23950, 23955), S, {"live": True}))
    assert a["side"] == "CE"


def test_runner_buffer_and_a_settings_change_apply_to_the_next_decision(env):
    svc, paper, clock, store, qs, _ = env
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24060, 24040, 24053)  # +3: no order
    assert acc_orders(store) == [] and svc.state["open"] is None
    svc.set_settings({"breakoutBufferPts": 10.0}, who="naveen")
    assert any(e["message"].startswith("Setting breakoutBufferPts: 5.0 -> 10.0 (by naveen)") for e in events(qs, "settings"))
    minute(svc, paper, clock, "09:32", 24053, 24058, 24050, 24057)  # +7: enough for 5, not for 10
    assert acc_orders(store) == [] and "need 10" in events(qs, "info")[-1]["message"]
    minute(svc, paper, clock, "09:33", 24057, 24062, 24055, 24060)  # +10: breakout
    o = svc.state["open"]
    assert (o["side"], o["entryAt"], o["strike"]) == ("CE", "09:34", 24000.0) and len(acc_orders(store)) == 1
    assert "+ 10 → buy CE at the next candle" in events(qs, "entry")[-1]["message"]


def test_buffer_setting_is_validated():
    from algo_adapters import orb_quick_fields
    from algo_settings import check
    f = next(x for x in orb_quick_fields() if x["key"] == "breakoutBufferPts")
    assert f["default"] == cfg.BREAKOUT_BUFFER_POINTS == 5.0
    assert check(orb_quick_fields(), {"breakoutBufferPts": 0}) == {"breakoutBufferPts": 0}
    with pytest.raises(ValueError):
        check(orb_quick_fields(), {"breakoutBufferPts": -1})


# ---------------------------------------------------------------- replay (orb_quick_replay.py)
def day_candles(closes_from_0930):
    """09:15-09:29 OR 23,950-24,050 (the 09:15 candle sets it), then one candle per close from 09:30."""
    rows = [candle("09:15", 24000, 24050, 23950, 24000)] + [candle(f"09:{m}", 24000, 24010, 23990, 24000) for m in range(16, 30)]
    for i, c in enumerate(closes_from_0930):
        m = 9 * 60 + 30 + i
        rows.append(candle(f"{m // 60:02d}:{m % 60:02d}", c, c, c, c))
    return rows


def opt_series(path):
    """{epoch: candle} from {hm: (open, high, low, close)}."""
    return {epoch(hm): {"time": epoch(hm), "open": o, "high": h, "low": lo, "close": c} for hm, (o, h, lo, c) in path.items()}


STRIKES = [float(k) for k in range(23700, 24401, 50)]


def test_replay_old_rule_trades_a_half_point_break_the_new_rule_does_not():
    spot = day_candles([24050.45, 24030, 24000, 24000])  # 09:30 closes 0.45 above the high, then falls back
    ce = opt_series({"09:31": (120, 121, 109, 110), "09:32": (110, 111, 105, 106)})
    pe = opt_series({"09:32": (100, 101, 99, 100), "09:33": (100, 121, 99, 120)})

    def oc(strike, side):
        return ce if side == "CE" else pe
    old, _ = replay_day(spot, {**S, "breakoutBufferPts": 0}, oc, STRIKES, LOT)
    assert [(t["trade"], t["side"], t["entryAt"], t["entryPrice"], t["exitReason"], t["exitPrice"]) for t in old] == [
        ("breakout", "CE", "09:31", 120, "stop", 110), ("reversal", "PE", "09:32", 100, "target", 120)]
    assert old[0]["pnl"] == -10 * 4 * LOT and old[1]["pnl"] == 20 * 4 * LOT
    new, log = replay_day(spot, S, oc, STRIKES, LOT)
    assert new == [] and any("only 0.45 pts above OR high 24,050, need 5" in e["message"] for e in log)


def test_replay_same_minute_target_and_stop_takes_the_stop_and_squares_off_at_1525():
    spot = day_candles([24060] + [24070] * 400)
    both = opt_series({"09:31": (120, 141, 109, 130)})  # target 140 and stop 110 in one minute
    t, _ = replay_day(spot, S, lambda k, side: both, STRIKES, LOT)
    assert t[0]["exitReason"] == "stop" and t[0]["exitPrice"] == 110
    flat_opt = {epoch("09:31"): {"time": epoch("09:31"), "open": 120, "high": 125, "low": 115, "close": 121}}
    m = 9 * 60 + 32
    while m < 15 * 60 + 25:
        hm = f"{m // 60:02d}:{m % 60:02d}"
        flat_opt[epoch(hm)] = {"time": epoch(hm), "open": 121, "high": 125, "low": 115, "close": 122}
        m += 1
    t, _ = replay_day(spot, S, lambda k, side: flat_opt, STRIKES, LOT)
    assert (t[0]["exitReason"], t[0]["exitAt"], t[0]["exitPrice"], t[0]["best"]) == ("15:25", "15:25", 122, 125)


def test_strike_selection_ignores_duplicate_strikes():
    ks = [25700, 25700, 25750, 25750, 25800, 25800]  # CE and PE legs: each strike twice
    assert L.strike_for(ks, 25770.2, "PE", 1) == (25750, 25800)
    assert L.strike_for(ks, 25794.5, "CE", 1) == (25800, 25750)
