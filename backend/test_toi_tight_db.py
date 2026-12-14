"""Trending OI Algo – Tight Exits on a real Postgres (ADR 0019): its own toi_tight_* tables and settings slug, the
classic algo's toi_algo_* rows and settings untouched, the strategy + account created once, and a restart reading the
tight trade's fields and halts back. Runs only with TEST_DATABASE_URL (a throwaway database: the toi_tight_*, pt_* and
th_* tables are TRUNCATEd)."""
import json
import os
from datetime import datetime

import pytest

import toi_tight_config as T
from main import strategy_live
from store import IST, PaperPgStore, PgStore
from strategies import ensure_algo_strategy
from toi_algo_replay import Replay
from toi_algo_service import ToiAlgoService
from toi_algo_store import PgToiStore

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="set TEST_DATABASE_URL to run the Postgres Tight Exits tests")
DAY = "2026-12-14"


@pytest.fixture
def pg():
    pg = PgStore(DSN)
    with pg._cursor() as cur:
        cur.execute("TRUNCATE toi_tight_events, toi_tight_state, toi_tight_candles, toi_tight_daily_summary, "
                    "toi_algo_state, th_algo_settings, th_algo_settings_log")
        cur.execute("TRUNCATE th_sessions, th_login_attempts, th_user_prefs, th_users RESTART IDENTITY CASCADE")
        cur.execute("TRUNCATE pt_accounts RESTART IDENTITY CASCADE")
        cur.execute("INSERT INTO th_users (username, display_name) VALUES ('naveen', 'Naveen')")
        cur.execute("INSERT INTO toi_algo_state (trade_date, state, updated_at) VALUES (%s, %s, now())",
                    (DAY, json.dumps({"marker": "classic"})))
    yield pg
    pg.close()


def tight(**kw):
    return ToiAlgoService(**kw, config=T)


def test_own_tables_settings_strategy_and_restart(pg):
    now = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
    sid = ensure_algo_strategy(pg, T.STRATEGY_NAME, T.CAPITAL, now, log=lambda m: None)
    assert ensure_algo_strategy(pg, T.STRATEGY_NAME, T.CAPITAL, now, log=lambda m: None) == sid
    paper = PaperPgStore(pg)
    st = paper.strategy(sid)
    assert (st["name"], st["kind"], st["capital"]) == (T.STRATEGY_NAME, "algo", 500000.0)

    toi = PgToiStore(pg, prefix=T.TABLE_PREFIX, slug=T.SLUG)
    r = Replay(DAY, make=tight, store=paper, toi_store=toi)
    r.svc.set_settings({"timeStopMin": 50}, who="naveen")
    r.run(until="11:40")
    saved = toi.state(DAY)
    o = saved["open"]
    assert o["profile"] == "tight" and o["lockStep"] == 1 and o["tight"]["timeStopMin"] == 50
    assert [e["type"] for e in toi.events(DAY) if e["type"] in ("entry", "stopMove")] == ["entry", "stopMove"]
    assert toi.candles(DAY)
    assert r.svc.broker.account["strategy_id"] == sid  # orders in its own account
    unreal, open_n = strategy_live(None, None, st, None, None, None, None, r.svc)
    assert open_n == 1

    with pg._cursor() as cur:
        cur.execute("SELECT state FROM toi_algo_state WHERE trade_date=%s", (DAY,))
        assert cur.fetchone()[0] == {"marker": "classic"}  # the classic algo's tables are untouched
        cur.execute("SELECT slug, overrides FROM th_algo_settings")
        assert cur.fetchall() == [(T.SLUG, {"timeStopMin": 50})]
        cur.execute("SELECT count(*) FROM toi_algo_events")
        classic_events = cur.fetchone()[0]
    assert PgToiStore(pg).settings() == {}  # the classic slug has no overrides

    saved["dayHalt"] = "day stop: P&L -6,100 <= -6,000: no new entries today"
    toi.save_state(DAY, saved, r.now)
    again = tight(store=paper, toi_store=toi, paper=r.svc.paper, instruments=r.inst, data=r.svc.data,
                  clock=lambda: r.now, mode="paper", holidays=set())
    again.tick(r.now)
    assert again.state["open"]["lockStep"] == 1 and again.state["dayHalt"].startswith("day stop")
    with pg._cursor() as cur:
        cur.execute("SELECT count(*) FROM toi_algo_events")
        assert cur.fetchone()[0] == classic_events
    r.close()


def test_unknown_prefix_is_refused(pg):
    with pytest.raises(ValueError):
        PgToiStore(pg, prefix="toi_algo; DROP TABLE x")
