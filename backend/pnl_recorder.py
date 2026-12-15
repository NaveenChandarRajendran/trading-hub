"""
pnl_recorder.py - records every active paper account's P&L once a minute for Trade Recap (ADR 0020). READ-ONLY on the
paper accounts: it never places, changes or cancels anything and changes no algo's code, settings or tables.

Each minute (hh:mm:00 + 3 s, 09:15-15:30 IST on trading days, holidays.py) it reads, per account active that day
(every algo's broker, every paper-service book loaded today): realized, unrealized (from the LTPs the engines already
hold: no Dhan call) and charges. Locks: one engine lock at a time, taken with a 200 ms timeout. If it is busy, that
source is skipped for this minute (a gap; logged once per source). Under the lock it only copies numbers; no
database, no network, no instrument lookup. It then writes ALL accounts in ONE batched insert on its own small pool
(RecapDb, 2 connections, never the shared pool). A failed write is kept and retried with the next minute; nothing is
raised into the engines or the feed. A restart resumes; minutes it missed stay missing.
"""
import logging
import threading
from datetime import time as dtime

from store import IST, PgStore

log = logging.getLogger("pnl_recorder")

LOCK_TIMEOUT = 0.2  # seconds: a busy engine is skipped for the minute, never waited on
SAMPLE_AT_SECOND = 3
FIRST, LAST = dtime(9, 15), dtime(15, 30)


class Source:
    """One lock and the engines behind it: read() -> [(account id, account name or None, engine day, engine)],
    called only with `lock` held."""

    def __init__(self, name, lock, read):
        self.name, self.lock, self.read = name, lock, read


def paper_sources(paper, algos):
    """The paper service's books (manual strategies: Paper Trading, Scalper, Trade Window, Telegram) under its lock,
    and each algo's broker under that algo's lock. algos: [(label, service or None)]."""
    out = []
    if paper is not None:
        out.append(Source("paper", paper.lock, lambda: [(b.account["id"], b.name, b.day, b.engine)
                                                        for b in list(paper.books.values())]))
    for label, svc in algos:
        if svc is not None and getattr(svc, "broker", None) is not None:
            out.append(Source(label, svc.lock, lambda svc=svc, label=label: [
                (svc.broker.account["id"], label, svc.broker.day, svc.broker.engine)]))
    return out


class PnlRecorder:
    def __init__(self, sources, db, clock, holidays=frozenset(), instruments=None):
        self.sources, self.db, self.clock, self.holidays = sources, db, clock, holidays
        self.instruments = instruments
        self.pending = []  # rows whose write failed, retried with the next minute
        self.last_minute = None
        self.skipped_logged = set()
        self._stop = threading.Event()
        self._thread = None
        self.seen_contracts = set()

    # ------------------------------------------------------------ the clock
    def start(self):
        self._thread = threading.Thread(target=self._run, name="pnl-recorder", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(1.0):
            try:
                self.tick(self.clock())
            except Exception:  # never let the loop die, never raise into anything else
                log.exception("pnl recorder tick failed")

    def due(self, now):
        """The minute ("HH:MM") to record now, or None."""
        if now.weekday() >= 5 or now.date().isoformat() in self.holidays:
            return None
        if not FIRST <= now.time().replace(second=0, microsecond=0) <= LAST or now.second < SAMPLE_AT_SECOND:
            return None
        minute = now.strftime("%H:%M")
        return None if (now.date(), minute) == self.last_minute else minute

    def tick(self, now):
        minute = self.due(now)
        if minute is None:
            return
        self.last_minute = (now.date(), minute)
        self.record(now.date().isoformat(), minute)

    # ------------------------------------------------------------ one minute
    def snapshot(self, day):
        """[(account id, name, realized, unrealized, charges, open security ids)] of every engine of `day`. One lock at
        a time; a lock busy for LOCK_TIMEOUT skips that source for this minute."""
        out = []
        for src in self.sources:
            if not src.lock.acquire(timeout=LOCK_TIMEOUT):
                if src.name not in self.skipped_logged:
                    self.skipped_logged.add(src.name)
                    log.warning("pnl recorder: %s busy for %.1f s; skipped this minute (gap)", src.name, LOCK_TIMEOUT)
                continue
            try:  # numbers only: no database, network or lookups while the lock is held
                for acc, name, eday, engine in src.read():
                    if engine is None or eday is None or eday.isoformat() != day:
                        continue
                    f = engine.funds()
                    sids = [s for s, p in engine.positions.items() if p.open_qty > 0 or p.sell_qty or p.buy_qty]
                    out.append((acc, name, f["realized"], engine.unrealized(), f["charges"], sids))
            except Exception as e:
                log.warning("pnl recorder: reading %s failed: %s", src.name, e)
            finally:
                src.lock.release()
        return out

    def record(self, day, minute):
        rows = []
        new_sids = set()
        for acc, _name, realized, unrealized, charges, sids in self.snapshot(day):
            rows.append({"trade_date": day, "account_id": acc, "minute": minute, "realized": realized,
                         "unrealized": unrealized, "charges": charges,
                         "net": round(realized + unrealized - charges, 2)})
            new_sids |= set(sids) - self.seen_contracts
        batch = self.pending + rows
        try:
            if batch:
                self.db.write_minutes(batch)
            self.pending = []
        except Exception as e:
            self.pending = batch[-5000:]  # kept for the next minute (a day is ~3,800 rows for 10 accounts)
            log.warning("pnl recorder write failed (%d rows kept for the next minute): %s", len(self.pending), e)
        if new_sids and self.instruments is not None:  # contract labels for the markers, outside any lock
            names = {}
            for sid in new_sids:
                try:
                    inst = self.instruments.get(sid) or {}
                except Exception:
                    inst = {}
                if inst:
                    names[sid] = (contract_label(inst), inst.get("lotSize"))
            try:
                if names:
                    self.db.save_contracts(names)
                self.seen_contracts |= set(names)
            except Exception as e:
                log.warning("pnl recorder: contract names not stored: %s", e)
        return rows


def contract_label(inst):
    if inst.get("strike") is not None:
        return f"{inst.get('symbol', '')} {float(inst['strike']):g} {inst.get('optionType', '')}".strip()
    return inst.get("name") or str(inst.get("securityId"))


# ---------------------------------------------------------------- storage (own pool)
class RecapDb:
    """Trade Recap's own small Postgres pool (2 connections: the recorder's writes, the page's reads), never the shared
    pool. Same commit / rollback as store.PgStore (its _cursor). The tables come from schema.sql (the shared store
    creates them at startup); this pool runs no DDL."""

    def __init__(self, dsn, maxconn=2):
        import psycopg2.pool
        self._pool = psycopg2.pool.ThreadedConnectionPool(1, maxconn, dsn)

    _cursor = PgStore._cursor

    def close(self):
        if not self._pool.closed:
            self._pool.closeall()

    def write_minutes(self, rows):
        from psycopg2.extras import execute_values
        with self._cursor() as cur:
            execute_values(cur, "INSERT INTO th_pnl_minute (trade_date, account_id, minute, realized, unrealized, charges, net) "
                                "VALUES %s ON CONFLICT (trade_date, account_id, minute) DO UPDATE SET realized=EXCLUDED.realized, "
                                "unrealized=EXCLUDED.unrealized, charges=EXCLUDED.charges, net=EXCLUDED.net",
                           [(r["trade_date"], r["account_id"], r["minute"], r["realized"], r["unrealized"], r["charges"], r["net"])
                            for r in rows])

    def save_contracts(self, names):
        from psycopg2.extras import execute_values
        with self._cursor() as cur:
            execute_values(cur, "INSERT INTO th_recap_contract (security_id, name, lot_size) VALUES %s "
                                "ON CONFLICT (security_id) DO NOTHING",
                           [(sid, n, lot) for sid, (n, lot) in names.items()])

    # reads for the page (read-only queries on the paper tables and the recorder's own)
    def minutes(self, day, account_id):
        with self._cursor() as cur:
            cur.execute("SELECT minute, realized, unrealized, charges, net FROM th_pnl_minute WHERE trade_date=%s AND "
                        "account_id=%s ORDER BY minute", (day, account_id))
            return [{"minute": r[0], "realized": r[1], "unrealized": r[2], "charges": r[3], "net": r[4]} for r in cur.fetchall()]

    def first_day(self):
        with self._cursor() as cur:
            cur.execute("SELECT min(trade_date) FROM th_pnl_minute")
            r = cur.fetchone()
            return r[0].isoformat() if r and r[0] else None

    def accounts(self):
        with self._cursor() as cur:
            cur.execute("SELECT a.id, a.name, a.created_at, a.archived_at, s.name, s.kind, s.user_id FROM pt_accounts a "
                        "LEFT JOIN th_strategies s ON s.id = a.strategy_id ORDER BY a.id")
            return [{"id": r[0], "accountName": r[1], "created": r[2].astimezone(IST).date().isoformat(),
                     "archived": r[3] is not None, "strategy": r[4], "kind": r[5], "userId": r[6]} for r in cur.fetchall()]

    def fill_count(self, account_id, day):
        with self._cursor() as cur:
            cur.execute("SELECT count(*) FROM pt_trades WHERE account_id=%s AND trade_date=%s", (account_id, day))
            return cur.fetchone()[0]

    def fills(self, account_id, day):
        with self._cursor() as cur:
            cur.execute("SELECT t.traded_at, t.security_id, t.side, t.qty, t.price, "
                        "t.brokerage + t.stt + t.transaction + t.sebi + t.stamp + t.gst, o.setup, o.reason, o.order_type, "
                        "o.oco_group FROM pt_trades t LEFT JOIN pt_orders o ON o.account_id = t.account_id AND o.id = t.order_id "
                        "WHERE t.account_id=%s AND t.trade_date=%s ORDER BY t.traded_at, t.id", (account_id, day))
            return [{"time": r[0].astimezone(IST).strftime("%H:%M:%S"), "security_id": r[1], "side": r[2], "qty": r[3],
                     "price": r[4], "charges": round(r[5], 2),
                     "order": {"setup": r[6] or "", "reason": r[7] or "", "order_type": r[8] or "", "oco_group": r[9] or ""}}
                    for r in cur.fetchall()]

    def contracts(self, sids):
        if not sids:
            return {}
        with self._cursor() as cur:
            cur.execute("SELECT security_id, name, lot_size FROM th_recap_contract WHERE security_id = ANY(%s)", (list(sids),))
            return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


class MemoryRecapDb:
    """The same methods in memory (tests, JSON-only setups): nothing survives a restart."""

    def __init__(self, accounts=(), fills=None):
        self.rows, self.names, self._accounts, self._fills, self.writes = {}, {}, list(accounts), dict(fills or {}), 0
        self.fail_next = 0

    def write_minutes(self, rows):
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("simulated write failure")
        self.writes += 1
        for r in rows:
            self.rows[(r["trade_date"], r["account_id"], r["minute"])] = dict(r)

    def save_contracts(self, names):
        for sid, v in names.items():
            self.names.setdefault(sid, v)

    def minutes(self, day, account_id):
        return [dict(r) for (d, a, _m), r in sorted(self.rows.items()) if d == day and a == account_id]

    def first_day(self):
        return min((d for d, _a, _m in self.rows), default=None)

    def accounts(self):
        return [dict(a) for a in self._accounts]

    def fill_count(self, account_id, day):
        return len(self._fills.get((account_id, day), []))

    def fills(self, account_id, day):
        return [dict(f) for f in self._fills.get((account_id, day), [])]

    def contracts(self, sids):
        return {s: self.names[s] for s in sids if s in self.names}

