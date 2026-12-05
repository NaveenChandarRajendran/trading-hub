"""ORB Quick on a real Postgres: the orb_quick_* tables (and the ORB Algo's orb_algo_* untouched), settings in
th_algo_settings (slug "orb-quick"), its strategy + account created once, a restart reading the open trade back, and
the summary with premium points. Runs only with TEST_DATABASE_URL (a throwaway database: the orb_quick_*, orb_algo_*,
th_algo_settings*, pt_* and th_* tables are TRUNCATEd)."""
import os
from datetime import datetime

import pytest

import orb_quick_config as cfg
from orb_store import QUICK_SUM, PgOrbStore
from paper_api import PaperService
from store import IST, PaperPgStore, PgStore
from strategies import ensure_algo_strategy
from test_orb_quick import CE24000, DAY, make, minute, morning, premium
from test_orb_service import Clock, Instruments, Market
from test_paper_api import FakeFeed

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="set TEST_DATABASE_URL to run the Postgres ORB Quick tests")


@pytest.fixture
def pg():
    pg = PgStore(DSN)
    with pg._cursor() as cur:
        cur.execute("TRUNCATE orb_quick_events, orb_quick_state, orb_quick_daily_summary, orb_algo_events, orb_algo_state, "
                    "orb_algo_daily_summary, th_algo_settings, th_algo_settings_log")
        cur.execute("TRUNCATE th_sessions, th_login_attempts, th_user_prefs, th_users RESTART IDENTITY CASCADE")
        cur.execute("TRUNCATE pt_accounts RESTART IDENTITY CASCADE")
        cur.execute("INSERT INTO th_users (username, display_name) VALUES ('naveen', 'Naveen')")
    yield pg
    pg.close()


def test_orb_quick_records_settings_restart_and_summary_on_postgres(pg):
    now = datetime(2026, 11, 13, 9, 0, tzinfo=IST)
    first = ensure_algo_strategy(pg, cfg.STRATEGY_NAME, cfg.CAPITAL, now, log=lambda m: None)
    assert ensure_algo_strategy(pg, cfg.STRATEGY_NAME, cfg.CAPITAL, now, log=lambda m: None) == first
    store = PaperPgStore(pg)
    clock, market = Clock(), Market()
    qs = PgOrbStore(pg, prefix="orb_quick", summary_cols=QUICK_SUM)
    paper = PaperService(store, FakeFeed(), Instruments(), clock=clock)
    svc = make(store, qs, paper, market, clock)
    assert svc.broker.account["strategy_id"] == first and svc.broker.account["name"] == "ORB Quick"
    svc.set_settings({"lots": 2}, who="naveen")
    morning(svc, paper, clock)
    minute(svc, paper, clock, "09:31", 24040, 24065, 24040, 24060)
    assert qs.state(DAY)["open"]["lots"] == 2
    assert [e["setup"] for e in qs.events(DAY) if e["type"] == "entry"] == ["breakout"]
    assert qs.settings_store.overrides(cfg.SLUG) == {"lots": 2}
    assert PgOrbStore(pg).events(DAY) == []  # nothing in the ORB Algo's tables
    market.history = [c for _t, c in sorted(svc.minutes.items())]
    paper.listeners.remove(svc.on_packet)
    again = make(store, qs, paper, market, clock)
    again.tick(clock.now)
    assert again.state["open"]["securityId"] == CE24000 and again.state["trades"] == 1
    premium(paper, clock, "09:40", 0, CE24000, 141.0)
    again.write_summary()
    rows = {r["setup"]: r for r in qs.summaries(DAY, DAY)}
    assert rows["breakout"]["trades"] == 1 and rows["breakout"]["premium_points"] == 20.9 and rows["reversal"]["trades"] == 0
