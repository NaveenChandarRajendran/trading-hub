"""Trade Recap (ADR 0020): the curve maths on the 14-Dec PE trade with the 26000 PE's real 1-minute prices, peak / low /
gave back, minute alignment and gaps, a no-trade day, markers and trades from fills, the exit reasons orders carry;
the recorder (never touches the database while holding an engine lock, a busy lock is a gap not a wait, one batched
insert a minute, a failed write retried, trading hours and holidays, restart resume, a real paper engine); the API with
a fake store (owner only, cache by fill count)."""
import json
import os
import shutil
import tempfile
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import recap as R
from pnl_recorder import MemoryRecapDb, PnlRecorder, Source, paper_sources
from store import IST

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = "2026-12-14"
PE = 260002  # any id: the 14-Dec 26000 PE


def at(hm, s=0, day=DAY):
    return datetime.fromisoformat(f"{day}T{hm}:{s:02d}").replace(tzinfo=IST)


def pe_closes():
    with open(os.path.join(HERE, "fixtures", "scenarios", "toi_2026-12-14.json"), encoding="utf-8") as f:
        px = json.load(f)
    return {datetime.fromtimestamp(c["time"], IST).strftime("%H:%M"): c["close"] for c in px["options"]["26000-PE"]}


# the real 14-Dec trade: 2 lots @ 130 at 10:18, 1 lot @ 238.15 at 12:16, the last lot @ 189.60 at 12:33 (lot 65)
FILLS = [{"time": "10:18:10", "security_id": PE, "side": "BUY", "qty": 130, "price": 130.0, "charges": 0.0, "order": {}},
         {"time": "12:16:22", "security_id": PE, "side": "SELL", "qty": 65, "price": 238.15, "charges": 0.0,
          "order": {"setup": "Trending OI partial S1"}},
         {"time": "12:33:10", "security_id": PE, "side": "SELL", "qty": 65, "price": 189.60, "charges": 0.0,
          "order": {"setup": "Trending OI Supertrend trail"}}]


def curve(fills, closes):
    """net each minute: the fills done by that minute (hh:mm:59), the option at that minute's close."""
    out = []
    for m in R.session_minutes():
        done = [f for f in fills if f["time"][:5] <= m]
        out.append({"minute": m, **R.net_at(done, {PE: closes.get(m)})})
    return out


# ---------------------------------------------------------------- maths
def test_the_14_dec_trade_curve():
    closes = pe_closes()
    pts = R.points(curve(FILLS, closes))
    assert len(pts) == 376 and pts[0]["t"] == "09:15" and pts[-1]["t"] == "15:30"
    s = R.summary(pts)
    assert s["final"] == 10903.75  # (238.15 - 130) x 65 + (189.60 - 130) x 65, before charges
    assert s["peak"] == {"t": "12:16", "net": 13565.5}  # 1 lot sold @ 238.15 + 1 lot at the 12:16 close
    assert s["low"]["t"] < "10:30" and s["low"]["net"] < 0  # the entry minute's dip
    assert s["gaveBack"] == round(s["peak"]["net"] - 10903.75, 2)
    assert pts[0]["net"] == 0.0  # before the entry


def test_net_at_matches_the_paper_engine_rules():
    n = R.net_at([{"security_id": 1, "side": "BUY", "qty": 65, "price": 100.0, "charges": 20.0},
                  {"security_id": 1, "side": "BUY", "qty": 65, "price": 110.0, "charges": 20.0},  # average 105
                  {"security_id": 1, "side": "SELL", "qty": 65, "price": 120.0, "charges": 25.0}], {1: 115.0})
    assert n == {"realized": 975.0, "unrealized": 650.0, "charges": 65.0, "net": 1560.0}
    assert R.net_at([], {})["net"] == 0.0  # a no-trade day


def test_summary_gaps_alignment_and_gave_back():
    rows = [{"minute": "09:14", "net": 5}, {"minute": "10:00", "net": 100}, {"minute": "09:20", "net": -50},
            {"minute": "11:00", "net": 100}, {"minute": "15:31", "net": 999}, {"minute": "12:00", "net": 300}]
    pts = R.points(rows)
    assert [p["t"] for p in pts] == ["09:20", "10:00", "11:00", "12:00"]  # session order, outside minutes dropped, gaps kept
    s = R.summary(pts)
    assert s["peak"] == {"t": "12:00", "net": 300.0} and s["low"] == {"t": "09:20", "net": -50.0}
    assert s["gaveBack"] == 0.0  # the peak is the final
    s = R.summary(R.points([{"minute": "10:00", "net": 100}, {"minute": "10:05", "net": 100}, {"minute": "10:06", "net": 40}]))
    assert s["peak"]["t"] == "10:00" and s["gaveBack"] == 60.0  # the first minute reaching the extreme
    assert R.summary([]) == {"peak": None, "low": None, "final": None, "gaveBack": None}


def test_trades_markers_and_reasons():
    fills = [{"time": "10:00:05", "security_id": 7, "side": "BUY", "qty": 130, "price": 100.0, "charges": 30.0, "order": {}},
             {"time": "10:20:05", "security_id": 7, "side": "BUY", "qty": 65, "price": 110.0, "charges": 15.0, "order": {}},
             {"time": "11:00:05", "security_id": 7, "side": "SELL", "qty": 65, "price": 120.0, "charges": 15.0,
              "order": {"setup": "ORB Quick breakout exit: target"}},
             {"time": "11:30:05", "security_id": 7, "side": "SELL", "qty": 130, "price": 90.0, "charges": 25.0,
              "order": {"reason": "Auto square-off 15:15"}},
             {"time": "12:00:05", "security_id": 8, "side": "SELL", "qty": 65, "price": 50.0, "charges": 5.0, "order": {}},
             {"time": "13:00:05", "security_id": 8, "side": "BUY", "qty": 65, "price": 60.0, "charges": 5.0, "order": {}}]
    name = lambda s: {7: "NIFTY 26000 CE", 8: "NIFTY 25900 PE"}[s]  # noqa: E731
    lots = lambda s: 65  # noqa: E731
    mk = R.markers(fills, name, lots, R.order_reason)
    assert [(m["t"], m["kind"]) for m in mk] == [("10:00", "entry"), ("10:20", "add"), ("11:00", "partial"),
                                                ("11:30", "exit"), ("12:00", "exit"), ("13:00", "entry")]
    assert mk[0]["label"] == "Entry BUY 2L NIFTY 26000 CE @ 100.00"
    assert mk[2]["label"].endswith("(target)") and mk[3]["label"].endswith("(square-off)")
    t = R.trades(fills, name, R.order_reason)
    assert len(t) == 2  # the sale at 12:00 had no entry today: not a trade
    first = t[0]
    assert (first["entry"], first["exit"], first["qty"], first["reason"], first["open"]) == ("10:00", "11:30", 195, "square-off", False)
    assert first["gross"] == round(65 * 120 + 130 * 90 - (130 * 100 + 65 * 110), 2) and first["charges"] == 85.0
    assert t[1]["open"] and t[1]["exit"] is None
    assert R.won_lost(t) == (0, 1)
    assert R.order_reason({"oco_group": "g", "order_type": "SL-M"}) == "SL"
    assert R.order_reason({"setup": "Trending OI stop loss"}) == "stop loss"
    assert R.order_reason({"setup": "Breakout CE"}) == ""  # the OI Breakout exit tag is its entry setup: no reason


# ---------------------------------------------------------------- the recorder
class SpyLock:
    """A lock that knows whether it is held; a busy one can be simulated."""

    def __init__(self, busy=False):
        self.held, self.busy, self.waited = False, busy, None

    def acquire(self, timeout=-1):
        if self.busy:
            t0 = time.monotonic()
            time.sleep(timeout)
            self.waited = time.monotonic() - t0
            return False
        self.held = True
        return True

    def release(self):
        self.held = False


class FakeEngine:
    def __init__(self, realized=0.0, unrealized=0.0, charges=0.0):
        self.r, self.u, self.c = realized, unrealized, charges
        self.positions = {}

    def funds(self):
        return {"realized": self.r, "charges": self.c}

    def unrealized(self):
        return self.u


class GuardDb(MemoryRecapDb):
    """Fails the test if a write happens while any engine lock is held."""

    def __init__(self, locks):
        super().__init__()
        self.locks = locks

    def write_minutes(self, rows):
        assert not any(lk.held for lk in self.locks), "database write while an engine lock is held"
        super().write_minutes(rows)


def recorder(sources, db, holidays=frozenset()):
    return PnlRecorder(sources, db, clock=lambda: at("10:00", 3), holidays=holidays)


def test_one_batched_write_a_minute_never_under_a_lock():
    a, b = SpyLock(), SpyLock()
    day = datetime.fromisoformat(DAY).date()
    db = GuardDb([a, b])
    srcs = [Source("algo A", a, lambda: [(12, "A", day, FakeEngine(1000.0, 250.0, 60.0))]),
            Source("paper", b, lambda: [(17, "B", day, FakeEngine(-300.0, 0.0, 40.0)), (18, "C", day, None)])]
    r = recorder(srcs, db)
    r.tick(at("10:00", 3))
    r.tick(at("10:00", 40))  # same minute: nothing more
    assert db.writes == 1
    assert db.rows[(DAY, 12, "10:00")]["net"] == 1190.0 and db.rows[(DAY, 17, "10:00")]["net"] == -340.0
    assert (DAY, 18, "10:00") not in db.rows  # no engine today: not active, not recorded


def test_a_busy_lock_is_a_gap_not_a_wait():
    busy, free = SpyLock(busy=True), SpyLock()
    day = datetime.fromisoformat(DAY).date()
    db = GuardDb([free])
    srcs = [Source("ORB Quick", busy, lambda: [(5, "Q", day, FakeEngine(1.0))]),
            Source("paper", free, lambda: [(6, "P", day, FakeEngine(2.0))])]
    r = recorder(srcs, db)
    t0 = time.monotonic()
    r.tick(at("11:00", 3))
    assert time.monotonic() - t0 < 1.0 and busy.waited < 0.5  # waited ~200 ms at most, then moved on
    assert (DAY, 5, "11:00") not in db.rows and (DAY, 6, "11:00") in db.rows  # that account's minute is a gap
    busy.busy = False
    r.tick(at("11:01", 3))
    assert (DAY, 5, "11:01") in db.rows


def test_failed_write_is_retried_next_minute_and_hours_and_holidays():
    lk = SpyLock()
    day = datetime.fromisoformat(DAY).date()
    db = GuardDb([lk])
    db.fail_next = 1
    r = recorder([Source("x", lk, lambda: [(1, "X", day, FakeEngine(10.0))])], db, holidays=frozenset({"2026-12-25"}))
    r.tick(at("09:30", 3))
    assert not db.rows and len(r.pending) == 1
    r.tick(at("09:31", 3))
    assert {k[2] for k in db.rows} == {"09:30", "09:31"} and not r.pending
    for t in (at("09:14", 30), at("15:31", 3), at("10:00", 1), at("10:00", 3, "2026-12-13"), at("10:00", 3, "2026-12-25")):
        assert r.due(t) is None  # before / after the session, before :03, a Sunday, a holiday
    assert r.due(at("15:30", 3)) == "15:30" and r.due(at("09:15", 5)) == "09:15"


def test_restart_resumes_without_filling_the_gap():
    lk = SpyLock()
    day = datetime.fromisoformat(DAY).date()
    db = GuardDb([lk])
    src = [Source("x", lk, lambda: [(1, "X", day, FakeEngine(10.0))])]
    recorder(src, db).tick(at("10:00", 3))
    recorder(src, db).tick(at("10:07", 3))  # a new process later: records now, not 10:01-10:06
    assert sorted(k[2] for k in db.rows) == ["10:00", "10:07"]
    assert [p["t"] for p in R.points(db.minutes(DAY, 1))] == ["10:00", "10:07"]


def test_recorder_on_a_real_paper_engine_reads_what_the_engine_says():
    from algo_service import AlgoBroker
    from dhan_feed import to_book
    from store import PaperJsonStore
    from test_paper_api import full
    from test_telegram import ATM_CE, Instruments
    tmp = tempfile.mkdtemp()
    try:
        clock = SimpleNamespace(now=at("10:00"))
        broker = AlgoBroker(PaperJsonStore(tmp), Instruments(), lambda: clock.now, holidays=set(), account_name="Algo X",
                            capital=500000.0)
        svc = SimpleNamespace(lock=threading.RLock(), broker=broker)
        broker.on_book(ATM_CE, to_book(full(ATM_CE, 100.0, 99.95, 100.05)), clock.now)
        broker.buy(ATM_CE, 2, clock.now, "test")
        broker.on_book(ATM_CE, to_book(full(ATM_CE, 120.0, 119.95, 120.05)), clock.now)
        db = MemoryRecapDb()
        r = PnlRecorder(paper_sources(None, [("Algo X", svc)]), db, clock=lambda: clock.now)
        r.tick(at("10:00", 3))
        row = db.rows[(DAY, broker.account["id"], "10:00")]
        assert row["net"] == broker.day_pnl() and row["unrealized"] == broker.engine.unrealized() > 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- the API
def client(db, user_id=1, now=at("16:00")):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import recap_api
    from auth import User
    from test_algo_service import signed_in
    app = signed_in(FastAPI(), User(user_id, "naveen", "Naveen", True))
    svc = recap_api.RecapService(db, lambda: now)
    recap_api.register(app, svc)
    return TestClient(app), svc


def test_api_accounts_and_recap_owner_only_and_cached():
    accounts = [{"id": 12, "accountName": "Trending OI Algo", "created": "2026-11-12", "archived": False,
                 "strategy": "Trending OI Algo", "kind": "algo", "userId": 1},
                {"id": 3, "accountName": None, "created": "2026-10-20", "archived": True, "strategy": "Scalp",
                 "kind": "manual", "userId": 1},
                {"id": 9, "accountName": None, "created": "2026-10-20", "archived": False, "strategy": "Theirs",
                 "kind": "manual", "userId": 2}]
    db = MemoryRecapDb(accounts, fills={(12, DAY): FILLS})
    for row in curve(FILLS, pe_closes()):
        db.write_minutes([{"trade_date": DAY, "account_id": 12, **row}])
    db.save_contracts({PE: ("NIFTY 26000 PE", 65)})
    c, svc = client(db)
    acc = c.get("/api/recap/accounts").json()["accounts"]
    assert [a["id"] for a in acc] == [12, 3] and acc[1]["name"] == "Scalp (since 20 Oct)" and not acc[1]["active"]
    r = c.get(f"/api/recap?day={DAY}&accounts=12,9").json()
    assert r["day"] == DAY and not r["live"] and r["recordingSince"] == DAY
    assert [a["id"] for a in r["accounts"]] == [12]  # someone else's account is never returned
    a = r["accounts"][0]
    assert a["final"] == 10903.75 and a["peak"]["t"] == "12:16" and (a["won"], a["lost"]) == (1, 0)
    assert [m["kind"] for m in a["markers"]] == ["entry", "partial", "exit"]
    assert a["markers"][0]["label"] == "Entry BUY 2L NIFTY 26000 PE @ 130.00"
    assert a["markers"][1]["label"].endswith("(partial S1)") and a["markers"][2]["label"].endswith("(Supertrend trail)")
    assert a["trades"][0]["net"] == 10903.75 and a["trades"][0]["reason"] == "Supertrend trail"
    calls = []
    real = db.fills
    db.fills = lambda acc_id, day: calls.append(1) or real(acc_id, day)
    c.get(f"/api/recap?day={DAY}&accounts=12")
    assert calls == []  # same fill count: the cache answers
    db._fills[(12, DAY)] = FILLS[:2]
    c.get(f"/api/recap?day={DAY}&accounts=12")
    assert calls == [1]  # the count changed: read again
    assert c.get("/api/recap?day=15-12-2026&accounts=12").status_code == 400
    assert c.get("/api/recap?accounts=a").status_code == 400


def test_create_app_wires_the_recorder_and_the_routes():
    from fastapi.testclient import TestClient

    from authfake import create_app
    from paper_api import PaperService
    from store import PaperJsonStore
    from test_api import FakeClient
    from test_paper_api import Clock, FakeFeed
    from test_telegram import Instruments
    from tracker import Tracker
    tmp = tempfile.mkdtemp()
    try:
        clock = Clock()
        paper = PaperService(PaperJsonStore(tmp), FakeFeed(), Instruments(), clock=clock)
        tracker = Tracker(FakeClient(), data_dir=tempfile.mkdtemp(), clock=clock)
        db = MemoryRecapDb()
        app = create_app(tracker, paper=paper, recap_db=db)
        with TestClient(app) as c:
            assert c.get("/api/recap/accounts").status_code == 200
            assert c.get("/api/recap?day=2026-10-21&accounts=").json()["accounts"] == []
        assert c.get("/api/recap/accounts").status_code == 200  # routes stay; the recorder thread is stopped
        bare = create_app(tracker, paper=paper)  # no recap store: no recorder, no routes
        assert TestClient(bare).get("/api/recap/accounts").status_code == 404
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
