"""
toi_tight_store.py - the Trending OI Algo – Tight Exits' records (ADR 0019): its decision log, state per day, evaluated
candles and daily summary in its own tables toi_tight_events / _state / _candles / _daily_summary (schema.sql), and its
settings in the shared th_algo_settings under slug "trending-oi-tight". The same shapes as toi_algo_store.py (the classic
algo's store, which this module doesn't touch). MemoryTightStore has the same methods for tests (nothing survives a
restart there).
"""
import copy
import json
from datetime import datetime

from algo_settings import MemorySettings, PgSettings
from store import IST, PgStore
from toi_tight_config import SLUG


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


class MemoryTightStore:
    def __init__(self, slug=SLUG):
        self.slug = slug
        self._events, self._states, self._candles, self._summaries = [], {}, {}, {}
        self.settings_store = MemorySettings()

    def add_event(self, ev):
        self._events.append({**copy.deepcopy(ev), "id": len(self._events) + 1})

    def events(self, day):
        return [dict(e) for e in self._events if e["day"] == day]

    def settings_history(self, limit=100):
        return self.settings_store.history(self.slug, limit)

    def save_state(self, day, state, now):
        self._states[day] = copy.deepcopy(state)

    def state(self, day):
        return copy.deepcopy(self._states.get(day))

    def states_between(self, from_day, to_day):
        return {d: copy.deepcopy(st) for d, st in sorted(self._states.items()) if from_day <= d <= to_day}

    def save_candle(self, row):
        self._candles[(row["day"], row["start"])] = dict(row)

    def candles(self, day):
        return sorted((dict(r) for (d, _), r in self._candles.items() if d == day), key=lambda r: r["start"])

    def save_summary(self, row):
        self._summaries[row["day"]] = dict(row)

    def summaries(self, from_day, to_day):
        return [dict(r) for d, r in sorted(self._summaries.items()) if from_day <= d <= to_day]

    def settings(self):
        return self.settings_store.overrides(self.slug)

    def save_settings(self, settings, now, changes=None, who=""):
        self.settings_store.save(self.slug, settings, changes or {}, who, now)


class PgTightStore:
    """On the backend's Postgres pool (store.PgStore._cursor)."""

    def __init__(self, pg, slug=SLUG):
        self.pg, self.p, self.slug = pg, "toi_tight", slug
        self.settings_store = PgSettings(pg)

    def add_event(self, ev):
        with self.pg._cursor() as cur:
            cur.execute(f"INSERT INTO {self.p}_events (trade_date, ts, type, side, message, details) VALUES (%s, %s, %s, %s, %s, %s)",
                        (ev["day"], ev["ts"], ev["type"], ev.get("side"), ev["message"], json.dumps(ev.get("details") or {})))

    def events(self, day):
        with self.pg._cursor() as cur:
            cur.execute(f"SELECT id, trade_date, ts, type, side, message, details FROM {self.p}_events WHERE trade_date=%s "
                        "ORDER BY id", (day,))
            return [{"id": r[0], "day": _iso(r[1]), "ts": r[2].astimezone(IST).isoformat(), "type": r[3], "side": r[4],
                     "message": r[5], "details": r[6] or {}} for r in cur.fetchall()]

    def settings_history(self, limit=100):
        return self.settings_store.history(self.slug, limit)

    def save_state(self, day, state, now):
        with self.pg._cursor() as cur:
            cur.execute(f"INSERT INTO {self.p}_state (trade_date, state, updated_at) VALUES (%s, %s, %s) "
                        "ON CONFLICT (trade_date) DO UPDATE SET state=EXCLUDED.state, updated_at=EXCLUDED.updated_at",
                        (day, json.dumps(state), now))

    def state(self, day):
        with self.pg._cursor() as cur:
            cur.execute(f"SELECT state FROM {self.p}_state WHERE trade_date=%s", (day,))
            r = cur.fetchone()
            return r[0] if r else None

    def states_between(self, from_day, to_day):
        with self.pg._cursor() as cur:
            cur.execute(f"SELECT trade_date, state FROM {self.p}_state WHERE trade_date BETWEEN %s AND %s ORDER BY trade_date",
                        (from_day, to_day))
            return {_iso(r[0]): r[1] for r in cur.fetchall()}

    COLS = ("open", "high", "low", "close", "supertrend", "st_up", "vwap", "vwap_future", "basis", "rsi", "toi_strength",
            "toi_sentiment", "no_trade")

    def save_candle(self, row):
        with self.pg._cursor() as cur:
            cur.execute(f"INSERT INTO {self.p}_candles (trade_date, candle_start, {', '.join(self.COLS)}) VALUES "
                        f"(%s, %s, {', '.join(['%s'] * len(self.COLS))}) ON CONFLICT (trade_date, candle_start) DO UPDATE SET "
                        + ", ".join(f"{c}=EXCLUDED.{c}" for c in self.COLS),
                        (row["day"], datetime.fromtimestamp(row["start"], IST), *(row.get(c) for c in self.COLS)))

    def candles(self, day):
        with self.pg._cursor() as cur:
            cur.execute(f"SELECT candle_start, {', '.join(self.COLS)} FROM {self.p}_candles WHERE trade_date=%s ORDER BY candle_start",
                        (day,))
            return [{"day": day, "start": int(r[0].timestamp()), **dict(zip(self.COLS, r[1:]))} for r in cur.fetchall()]

    SUM = ("trades", "wins", "losses", "adds", "partials", "gross_pnl", "charges", "net_pnl")

    def save_summary(self, row):
        with self.pg._cursor() as cur:
            cur.execute(f"INSERT INTO {self.p}_daily_summary (trade_date, {', '.join(self.SUM)}, updated_at) VALUES "
                        f"(%s, {', '.join(['%s'] * len(self.SUM))}, %s) ON CONFLICT (trade_date) DO UPDATE SET "
                        + ", ".join(f"{c}=EXCLUDED.{c}" for c in (*self.SUM, "updated_at")),
                        (row["day"], *(row[c] for c in self.SUM), row["updated_at"]))

    def summaries(self, from_day, to_day):
        with self.pg._cursor() as cur:
            cur.execute(f"SELECT trade_date, {', '.join(self.SUM)} FROM {self.p}_daily_summary WHERE trade_date BETWEEN %s AND %s "
                        "ORDER BY trade_date", (from_day, to_day))
            return [{"day": _iso(r[0]), **dict(zip(self.SUM, r[1:]))} for r in cur.fetchall()]

    def settings(self):
        return self.settings_store.overrides(self.slug)

    def save_settings(self, settings, now, changes=None, who=""):
        self.settings_store.save(self.slug, settings, changes or {}, who, now)


class TightPool:
    """Tight Exits' own small connection pool (2 by default) on the same database: its toi_tight_* tables and its
    settings never take or wait for a connection of the shared pool (store.PgStore, 4) that the other algos, the paper
    engine and the pages use. Same commit / rollback behaviour as store.PgStore (whose code is not changed). The schema
    is created by the shared store at startup, so this pool runs no DDL."""

    def __init__(self, dsn, maxconn=2):
        import psycopg2.pool
        self._pool = psycopg2.pool.ThreadedConnectionPool(1, maxconn, dsn)

    _cursor = PgStore._cursor

    def close(self):
        if not self._pool.closed:
            self._pool.closeall()
