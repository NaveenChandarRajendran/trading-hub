"""Telegram alerts for the PAPER algos and the 15:31 day summary (ADR 0018): AlgoBroker's fill hook on the real paper
engine, entry / add / partial / exit / square-off texts, the summary over the paper store, and that an alert never
stops a trade. No Telegram, no Dhan."""
import shutil
import tempfile
from datetime import time, timedelta

import pytest

import algo_alerts as A
from algo_service import AlgoBroker
from dhan_feed import to_book
from paper_trading import PAPER_TAG
from store import PaperJsonStore
from test_paper_api import Clock, at, full
from test_telegram import ATM_CE, LOT, Instruments


class Svc:
    """Stands in for an algo service: its broker and the open-trade state the entry message reads."""

    def __init__(self, broker, state=None):
        self.broker, self.state = broker, state if state is not None else {"open": None}


@pytest.fixture
def env():
    tmp = tempfile.mkdtemp()
    store, clock, sent = PaperJsonStore(tmp), Clock(), []
    inst = Instruments()

    def broker(name, square_off=None):
        return AlgoBroker(store, inst, clock, holidays=set(), variant="T", account_name=name, capital=500000.0,
                          square_off=square_off)

    yield store, clock, sent, broker
    shutil.rmtree(tmp, ignore_errors=True)


def quote(b, clock, ltp, bid, ask, sid=ATM_CE):
    b.on_book(sid, to_book(full(sid, ltp, bid, ask)), clock())


def later(clock, seconds=3):
    clock.now = clock.now + timedelta(seconds=seconds)


def test_entry_then_target_exit_messages(env):
    store, clock, sent, broker = env
    b = broker("ORB Quick")
    svc = Svc(b)
    alerts = A.AlgoAlerts([{"name": "ORB Quick", "service": svc, "mode": "paper"}], sent.append, clock)
    quote(b, clock, 100.0, 99.5, 100.5)
    order = b.buy(ATM_CE, 2, clock(), "ORB Quick breakout")
    alerts.flush()
    assert not sent  # waits SETTLE seconds so the algo can store its target / stop
    svc.state["open"] = {"securityId": ATM_CE, "targetPts": 20, "target": order["avg_price"] + 20,
                         "stop": order["avg_price"] - 10, "name": "Breakout", "entrySpot": 22811.35}
    later(clock)
    alerts.flush()
    msg = sent[-1]
    assert msg.startswith(f"{PAPER_TAG} · 🟢 ORB Quick ENTRY · 09:20")
    assert "NIFTY 22800 CE · 2 lots (150 qty) @ ₹100.50" in msg and "Target ₹120.50 · SL ₹90.50" in msg
    assert "Breakout · NIFTY 22,811.35" in msg

    clock.now = at("09:40")
    quote(b, clock, 121.0, 120.5, 121.5)
    b.sell(ATM_CE, 2, clock(), "ORB Quick breakout exit: target")
    later(clock)
    alerts.flush()
    msg = sent[-1]
    assert msg.startswith(f"{PAPER_TAG} · ✅ ORB Quick EXIT · 09:40 · TARGET")
    assert "NIFTY 22800 CE · 150 qty · ₹100.50 → ₹120.50" in msg
    gross = round((120.5 - 100.5) * 150, 2)
    assert f"gross +₹{gross:,.2f}" in msg and "ORB Quick today: +₹" in msg and "· 1 trade" in msg
    assert len(sent) == 2
    alerts.flush()
    assert len(sent) == 2  # each fill once


def test_engine_square_off_and_a_stop_loss(env):
    store, clock, sent, broker = env
    b = broker("ORB Algo", square_off=time(15, 25))
    alerts = A.AlgoAlerts([{"name": "ORB Algo", "service": Svc(b), "mode": "paper"}], sent.append, clock)
    quote(b, clock, 100.0, 99.5, 100.5)
    b.buy(ATM_CE, 1, clock(), "ORB Range breakout")
    later(clock)
    alerts.flush()
    assert "🟢 ORB Algo ENTRY" in sent[-1] and "1 lot (75 qty)" in sent[-1]
    clock.now = at("15:25")
    quote(b, clock, 90.0, 89.5, 90.5)
    b.on_time(clock())
    later(clock)
    alerts.flush()
    assert sent[-1].startswith(f"{PAPER_TAG} · ⏹ ORB Algo EXIT · 15:25 · 15:25 SQUARE-OFF") and "Net −₹" in sent[-1]


def test_add_partial_and_a_sentence_reason(env):
    store, clock, sent, broker = env
    b = broker("Trending OI Algo")
    state = {"open": None}
    alerts = A.AlgoAlerts([{"name": "Trending OI Algo", "service": Svc(b, state), "mode": "paper"}], sent.append, clock)
    quote(b, clock, 100.0, 99.5, 100.5)
    b.buy(ATM_CE, 2, clock(), "Trending OI entry CE")
    state["open"] = {"securityId": ATM_CE, "stop": {"dir": "below", "price": 22750.0}, "targets": [["R1", 22900.0]]}
    b.buy(ATM_CE, 1, clock(), "Trending OI add (pyr)")
    later(clock)
    alerts.flush()
    assert "🟢 Trending OI Algo ENTRY" in sent[0] and "Stop: NIFTY close below 22,750.00" in sent[0]
    assert "Targets: R1 22,900.00" in sent[0]
    assert "➕ Trending OI Algo ADD" in sent[1] and "+1 lot (75 qty) @ ₹100.50 · now 225 qty" in sent[1]
    quote(b, clock, 110.0, 109.5, 110.5)
    b.sell(ATM_CE, 1, clock(), "Trending OI partial R1")
    b.exit(ATM_CE, clock(), "Trending OI Spot stop: 5-min candle closed below 22,750.00")
    later(clock)
    alerts.flush()
    assert "🟡 Trending OI Algo PARTIAL EXIT" in sent[2] and "(partial R1)" in sent[2] and "150 qty still open" in sent[2]
    assert "✅ Trending OI Algo EXIT" in sent[3] and "Why: Spot stop: 5-min candle closed below 22,750.00" in sent[3]
    assert "· 225 qty · ₹100.50 → ₹109.50" in sent[3]


def test_signals_and_off_algos_are_not_hooked_and_an_alert_never_stops_a_trade(env):
    store, clock, sent, broker = env
    b = broker("ORB Quick")
    A.AlgoAlerts([{"name": "ORB Quick", "service": Svc(b), "mode": "signals"}], sent.append, clock)
    assert b.listeners == []
    b.listeners.append(lambda *a: 1 / 0)
    quote(b, clock, 100.0, 99.5, 100.5)
    assert b.buy(ATM_CE, 1, clock(), "x")["status"] == "FILLED"
    assert b.open_qty(ATM_CE) == LOT


def test_reasons():
    assert A.reason_of("ORB Quick breakout exit: target") == "target"
    assert A.reason_of("Square-off 15:25") == "Square-off 15:25"
    assert A.reason_of("Trending OI stop hit") == "stop hit"
    assert A.reason_label("15:25") == "15:25 SQUARE-OFF" and A.reason_label("Square-off 15:15") == "15:15 SQUARE-OFF"
    assert A.reason_label("stop") == "STOP"
    assert A.reason_label("Premium stop: LTP 80 <= entry 100 - 20%") == ""


def test_entry_lines_for_each_algo_shape():
    sid = 7
    orb = Svc(None, {"setups": {"a": {"open": {"securityId": sid, "dir": "short", "stop": 22850.0}}}})
    assert A.entry_lines(orb, sid) == ["Stop: NIFTY close above 22,850.00"]
    oib = Svc(None, None)
    oib.state = None
    oib.states = {"NIFTY": {"open": {"securityId": sid, "stopPct": 20, "targetPct": 40, "target": 22900.0,
                                     "stop": {"dir": "below", "price": 22700.0}, "reason": "close above R1"}}}
    assert A.entry_lines(oib, sid) == ["Premium target +40% · SL −20%", "Stop: NIFTY close below 22,700.00",
                                       "NIFTY target 22,900.00", "Why: close above R1"]
    assert A.entry_lines(oib, 99) == []


def test_day_summary_over_the_store(env):
    store, clock, sent, broker = env
    clock.now = at("10:00", "2026-10-20")  # an earlier day this month counts in the month's net
    q = broker("ORB Quick")
    quote(q, clock, 100.0, 99.5, 100.5)
    q.buy(ATM_CE, 1, clock(), "ORB Quick breakout")
    quote(q, clock, 110.0, 109.5, 110.5)
    q.sell(ATM_CE, 1, clock(), "ORB Quick breakout exit: target")
    prev_net = q.day_pnl()

    clock.now = at("10:00")  # 2026-10-21
    quote(q, clock, 100.0, 99.5, 100.5)
    q.buy(ATM_CE, 1, clock(), "ORB Quick breakout")
    quote(q, clock, 90.0, 89.5, 90.5)
    q.sell(ATM_CE, 1, clock(), "ORB Quick breakout exit: stop")
    today_net = q.day_pnl()
    broker("Trending OI Algo")  # an account with no trades today

    algos = [{"name": "ORB Quick", "account": "ORB Quick", "mode": "paper"},
             {"name": "ORB Algo", "account": "ORB Algo", "mode": "off"},
             {"name": "Trending OI Algo", "account": "Trending OI Algo", "mode": "paper"},
             {"name": "OI Breakout Algo", "account": "Algo", "mode": "signals"}]
    name_of = lambda sid: A.contract_of(Instruments().get(sid), sid)  # noqa: E731
    text = A.day_summary(store, "2026-10-21", algos, [], name_of, lambda d: d.weekday() < 5)
    lines = text.splitlines()
    assert lines[0] == f"{PAPER_TAG} · Day summary · Wed 21 Oct 2026"
    assert f"TOTAL   net {A.inr(today_net, True)}" in text and "Trades 1 · won 0 · lost 1" in text
    assert f"❌ ORB Quick   {A.inr(today_net, True)}" in text and "   1 trade · lost 1" in text
    assert "   NIFTY 22800 CE −₹" in text and "(stop)" in text
    assert "⏸ ORB Algo   off today" in text and "➖ Trending OI Algo   no trades" in text
    assert "📡 OI Breakout Algo   signals only (no paper trades)" in text
    assert "── Manual (Telegram strategy) ──" in text and "➖ Manual   no trades" in text
    mtd = round(prev_net + today_net, 2)
    assert lines[-1] == f"Month to date: net {A.inr(mtd, True)} (15 trading days)"  # 1–21 Oct 2026, weekdays


def test_no_trades_anywhere():
    text = A.summary_text("2026-12-14", [("ORB Quick", A.OFF)], {"trades": 0, "wins": 0, "losses": 0, "gross": 0.0,
                                                                "charges": 0.0, "net": 0.0, "lines": [], "open": 0}, 0.0, 1)
    assert "TOTAL   no trades today" in text and text.endswith("Month to date: net ₹0.00 (1 trading day)")


def test_oi_breakout_exit_reason_comes_from_its_closed_trade(env):
    store, clock, sent, broker = env
    b = broker("Algo")
    svc = Svc(b)
    svc.state, svc.states = None, {"NIFTY": {"open": None, "closed": []}}
    alerts = A.AlgoAlerts([{"name": "OI Breakout Algo", "service": svc, "mode": "paper"}], sent.append, clock)
    quote(b, clock, 100.0, 99.5, 100.5)
    b.buy(ATM_CE, 1, clock(), "Breakout CE")
    clock.now = at("09:40")
    quote(b, clock, 121.0, 120.5, 121.5)
    b.exit(ATM_CE, clock(), "Breakout CE")  # the OI Breakout's exit keeps its entry's tag
    why = "Premium target: LTP 121 >= entry 100.5 + 20%"
    svc.states["NIFTY"]["closed"].append({"securityId": ATM_CE, "exitAt": "09:40:00", "exitReason": why})
    later(clock)
    alerts.flush()
    assert "✅ OI Breakout Algo EXIT · 09:40\n" in sent[-1] and f"Why: {why}" in sent[-1]
    r = A.group_report(store, [b.account["id"]], "2026-10-21", lambda sid: "NIFTY 22800 CE", service=svc)
    assert r["lines"] == [f"   NIFTY 22800 CE {A.inr(r['net'], True)} ({why})"]
