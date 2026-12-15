"""
recap_api.py - Trade Recap's routes (ADR 0020). READ-ONLY, behind the login like every route.
    GET /api/recap/accounts                         the signed-in user's paper accounts (algo and manual)
    GET /api/recap?day=YYYY-MM-DD&accounts=12,17    each account's minute curve, peak / low / final / gave back, won /
                                                    lost, markers and trades for that day
Every read goes through the recap's own pool (pnl_recorder.RecapDb), never the shared one. A day's fills and orders are
cached per account and re-read only when that account's fill count changed.
"""
import re
import threading
from datetime import date as Date

from fastapi import HTTPException, Query, Request

import recap as R

DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class RecapService:
    def __init__(self, db, clock, instruments=None, holidays=frozenset()):
        self.db, self.clock, self.instruments, self.holidays = db, clock, instruments, holidays
        self._cache, self._lock = {}, threading.Lock()  # (account, day) -> (fill count, fills)

    def accounts(self, user_id):
        """[{id, name, kind, active, since}] of the user's paper accounts (Strategy Builder's options accounts are not
        paper-engine accounts: not here, v1). Older capital periods of a strategy are named with their start date."""
        rows = [a for a in self.db.accounts() if a.get("userId") == user_id and a.get("kind") in ("manual", "algo")]
        out = []
        for a in rows:
            name = a.get("strategy") or a.get("accountName") or f"Account {a['id']}"
            if a.get("archived"):
                name += f" (since {Date.fromisoformat(a['created']):%d %b})"
            out.append({"id": a["id"], "name": name, "kind": a["kind"], "active": not a.get("archived")})
        return sorted(out, key=lambda x: (not x["active"], x["kind"] != "algo", x["name"]))

    def _fills(self, account_id, day):
        n = self.db.fill_count(account_id, day)
        key = (account_id, day)
        with self._lock:
            hit = self._cache.get(key)
        if hit and hit[0] == n:
            return hit[1]
        fills = self.db.fills(account_id, day)
        with self._lock:
            self._cache[key] = (n, fills)
        return fills

    def _names(self, fills):
        sids = {f["security_id"] for f in fills}
        known = self.db.contracts(sids)
        for sid in sids - set(known):
            inst = None
            try:
                inst = self.instruments.get(sid) if self.instruments is not None else None
            except Exception:
                inst = None
            if inst:
                from pnl_recorder import contract_label
                known[sid] = (contract_label(inst), inst.get("lotSize"))
        return known

    def account(self, account_id, name, day):
        rows = self.db.minutes(day, account_id)
        pts = R.points(rows)
        fills = self._fills(account_id, day)
        names = self._names(fills)
        name_of = lambda sid: (names.get(sid) or (f"#{sid}", None))[0]  # noqa: E731
        lot_of = lambda sid: (names.get(sid) or (None, None))[1]  # noqa: E731
        trades = R.trades(fills, name_of, R.order_reason)
        won, lost = R.won_lost(trades)
        return {"id": account_id, "name": name, "points": pts, **R.summary(pts), "won": won, "lost": lost,
                "markers": R.markers(fills, name_of, lot_of, R.order_reason), "trades": trades}

    def recap(self, user_id, day, ids):
        mine = {a["id"]: a["name"] for a in self.accounts(user_id)}
        now = self.clock()
        today = now.date().isoformat()
        trading = now.weekday() < 5 and today not in self.holidays
        live = day == today and trading and "09:15" <= now.strftime("%H:%M") <= "15:30"
        return {"day": day, "today": today, "live": live, "marketOpen": live, "recordingSince": self.db.first_day(),
                "asOf": now.isoformat(timespec="seconds"),
                "accounts": [self.account(i, mine[i], day) for i in ids if i in mine]}


def register(app, svc):
    @app.get("/api/recap/accounts")
    def recap_accounts(request: Request):
        return {"accounts": svc.accounts(request.state.user.id)}

    @app.get("/api/recap")
    def recap(request: Request, day: str = Query(""), accounts: str = Query("")):
        day = day or svc.clock().date().isoformat()
        if not DAY.fullmatch(day):
            raise HTTPException(400, "day looks like 2026-12-15")
        try:
            ids = [int(x) for x in accounts.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(400, "accounts: account ids, comma-separated") from None
        if len(ids) > 6:
            raise HTTPException(400, "at most 6 accounts at a time")
        return svc.recap(request.state.user.id, day, ids)
