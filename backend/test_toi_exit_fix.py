"""The Trending OI Algo's exit path (reports bug, 14-Dec-2026). On 26-Nov, 30-Nov, 10-Dec and 11-Dec a NIFTY tick at
15:15:00 sent the algo's own square-off exit just as the paper engine stopped taking orders: the order error skipped
the close, the engine's own square-off sold the option, and the trade stayed "open" in the state for good (Reports and
the daily summary counted 0 won / 0 lost). Now: an exit at / after the square-off goes through the engine's square-off,
a flat account closes the trade from the engine's last sell, any exit / partial error is retried on the next tick (the
stop keeps being checked) with an error event and one alert, a still-open trade at 15:16 is reported, and a restart
fills in the P&L from the paper fills."""
import algo_alerts as A
import trending_oi_algo_config as cfg
from paper_engine import OrderError
from test_toi_algo_service import (DAY, OPTS, acc, at, books, entry, env, events, index, make, sid)  # noqa: F401

CE = sid(23200, "CE")


def sells(store):
    return [x for x in store.orders(acc(store, cfg.ACCOUNT_NAME), DAY) if x["side"] == "SELL"]


def with_alerts(svc, clock):
    """The Telegram hook on this algo: (messages sent, the AlgoAlerts instance)."""
    sent = []
    alerts = A.AlgoAlerts([{"name": "Trending OI Algo", "service": svc, "mode": "paper"}], sent.append, clock)
    return sent, alerts


def test_a_tick_at_1515_closes_the_trade_through_the_engine_square_off(env):
    svc, paper, clock, store, toi, _ = env
    entry(svc, paper, clock)
    avg = svc.state["open"]["avg"]
    books(paper, clock, {CE: 95.0})
    index(paper, clock, at("15:15"), 23230.0)  # the 26-Nov sequence: an index tick at exactly 15:15:00
    assert svc.state["open"] is None
    t = svc.state["closed"][0]
    s = sells(store)
    assert len(s) == 1 and s[0]["reason"].startswith("Auto square-off")  # one sale: the engine's square-off
    assert t["pnl"] == round((s[0]["avg_price"] - avg) * 130, 2) and t["pnl"] < 0
    assert not events(toi, "error")
    row = svc.write_summary(at("15:35"))
    assert (row["wins"], row["losses"]) == (0, 1)


def test_the_engine_square_off_first_then_the_algo_closes_from_its_last_sell(env):
    svc, paper, clock, store, toi, _ = env
    entry(svc, paper, clock)
    books(paper, clock, {CE: 95.0})
    clock.now = at("15:15")
    svc.tick(clock.now)  # the timer: the engine's square-off sells, then the rules' square-off finds the account flat
    assert svc.state["open"] is None and svc.state["closed"][0]["pnl"] is not None
    assert len(sells(store)) == 1
    assert any("already flat" in e["message"] for e in events(toi, "info"))


def test_one_telegram_exit_message_for_the_square_off(env):
    svc, paper, clock, store, toi, _ = env
    sent, alerts = with_alerts(svc, clock)
    entry(svc, paper, clock)
    books(paper, clock, {CE: 95.0})
    index(paper, clock, at("15:15"), 23230.0)  # the algo's exit goes through the engine's square-off
    clock.now = at("15:15", 5)
    svc.tick(clock.now)  # the engine's own square-off runs again: nothing left to sell
    alerts.flush(at("15:16"))
    exits = [m for m in sent if " EXIT " in m]
    assert len(exits) == 1 and "15:15 SQUARE-OFF" in exits[0]


def test_an_exit_rejected_at_1300_is_retried_and_the_stop_still_works(env):
    svc, paper, clock, store, toi, _ = env
    sent, _ = with_alerts(svc, clock)
    entry(svc, paper, clock)
    real = svc.broker.exit
    calls = []

    def refuse(*a, **k):
        calls.append(a)
        raise OrderError("simulated rejection")
    svc.broker.exit = refuse
    books(paper, clock, {CE: 80.0})
    index(paper, clock, at("13:00"), 23179.0)  # below the day low: the stop asks for an exit, the order errors
    o = svc.state["open"]
    assert o is not None and not o.get("exiting") and len(calls) == 1
    assert [e for e in events(toi, "error") if "Exit (stop loss) not filled: simulated rejection" in e["message"]]
    assert [m for m in sent if "exit (stop loss) not filled" in m]
    index(paper, clock, at("13:00", 1), 23178.0)  # the next tick checks the stop again (logged / alerted once)
    assert len(calls) == 2 and len([m for m in sent if "not filled" in m]) == 1
    svc.broker.exit = real
    index(paper, clock, at("13:00", 2), 23177.0)
    assert svc.state["open"] is None and svc.state["closed"][0]["pnl"] < 0 and svc.state["stopped"] == ["CE"]


def test_a_failed_partial_is_retried(env):
    svc, paper, clock, store, toi, _ = env
    entry(svc, paper, clock)
    real = svc.broker.sell
    svc.broker.sell = lambda *a, **k: (_ for _ in ()).throw(OrderError("simulated"))
    books(paper, clock, {CE: 150.0})
    index(paper, clock, at("10:01"), 23300.0)  # R1
    o = svc.state["open"]
    assert o["lots"] == 2 and not o.get("partialPending") and o["partials"] == 0
    svc.broker.sell = real
    index(paper, clock, at("10:01", 1), 23300.5)
    assert svc.state["open"]["lots"] == 1 and svc.state["open"]["partials"] == 1


def test_still_open_at_1516_is_reported_once(env):
    svc, paper, clock, store, toi, _ = env
    sent, _ = with_alerts(svc, clock)
    entry(svc, paper, clock)
    svc.broker.on_time = lambda now: None  # an engine that never squares off (and refuses the exit)
    svc.broker.exit = lambda *a, **k: (_ for _ in ()).throw(OrderError("market closed"))
    for t in (at("15:15", 2), at("15:16", 1), at("15:17")):
        clock.now = t
        svc.tick(t)
    errs = [e for e in events(toi, "error") if e["message"].startswith("Square-off: still open at 15:16")]
    assert len(errs) == 1 and len([m for m in sent if "Square-off: still open" in m]) == 1


def test_a_restart_after_the_position_closed_fills_in_the_pnl(env):
    svc, paper, clock, store, toi, market = env
    entry(svc, paper, clock)
    avg = svc.state["open"]["avg"]
    books(paper, clock, {CE: 120.0})
    price = svc.broker.exit(CE, at("09:52"), "manual test exit")
    paper.listeners.remove(svc.on_packet)
    again = make(store, toi, paper, market, clock)
    clock.now = at("09:53")
    again.tick(clock.now)
    t = again.state["closed"][0]
    assert t["pnl"] == round((price - avg) * 130, 2) and t["exitPrice"] == price and t["exitAt"] == "09:52"
