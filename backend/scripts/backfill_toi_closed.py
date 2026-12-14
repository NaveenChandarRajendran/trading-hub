"""
scripts/backfill_toi_closed.py - one-off repair of the Trending OI Algo's records after the 15:15 square-off bug
(fixed 14-Dec-2026, test_toi_exit_fix.py): on some finished days the trade stayed "open" in toi_algo_state although
the paper engine had sold it, so Reports and the daily summary counted 0 won / 0 lost.

For every FINISHED day (never today) whose state still has an open trade, it rebuilds the closed trade from that
day's paper fills of the algo's account: the round trip of the same option (security id) that started at or after
the trade's entry candle, i.e. matched by security id + time window, never by day totals. Then:
  * toi_algo_state: the trade moves from "open" to "closed" (exit time, exit price, P&L, charges; "rebuilt" note);
  * toi_algo_daily_summary: wins / losses recounted from the closed trades (nothing else changes).
A day is refused (left as it is) when the closed trades' P&L doesn't add up to the account's realized P&L that day.

    python scripts/backfill_toi_closed.py --dry-run     # prints each day: trade, rebuilt exit, P&L vs realized
    python scripts/backfill_toi_closed.py               # backs up the rows it will touch (JSON), then writes

Idempotent: a repaired day has no open trade, so a second run finds nothing to do. Reads DATABASE_URL from
backend/.env.local. Paper records only: no orders, no Dhan.
"""
import argparse
import copy
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from scalper_reports import round_trips  # noqa: E402

TOLERANCE = 0.05  # ₹: rounding between the stored realized P&L and the fills
NOTE = "rebuilt from the paper fills (backfill of the 15:15 square-off bug, 14-Dec-2026)"


def plan_day(day, state, summary, fills, realized):
    """What to change on one finished day. state: toi_algo_state JSON; summary: its toi_algo_daily_summary row or None;
    fills: that day's fills of the algo's account (store.trades_between); realized: the account's realized P&L that day.
    Returns None (nothing to do) or {"day", "ok", "why", "trade", "exitAt", "exitPrice", "pnl", "realized", "total",
    "state", "summary"} - "state" / "summary" are the new rows when ok."""
    o = (state or {}).get("open")
    if not o:
        return None
    out = {"day": day, "ok": False, "why": "", "realized": round(realized, 2), "exitAt": None, "exitPrice": None,
           "pnl": None, "total": None, "state": None, "summary": None,
           "trade": f"{o.get('side')} {o.get('strike')} entry {o.get('entryAt')} @ {o.get('avg')} ({o.get('lots')} lots open)"}
    sid = o.get("securityId")
    if not sid:
        out["why"] = "the open trade has no option (the entry never filled)"
        return out
    closed_trips, still_open = round_trips(fills)
    if any(t["securityId"] == sid for t in still_open):
        out["why"] = "the option is still held in the paper account"
        return out
    used = set()
    for t in state.get("closed", []):  # trips already behind the day's closed trades
        i = _match(closed_trips, t.get("securityId"), t.get("entryAt"), used)
        if i is not None:
            used.add(i)
    i = _match(closed_trips, sid, o.get("entryAt"), used)
    if i is None:
        out["why"] = f"no closed paper round trip of {sid} from {o.get('entryAt')}"
        return out
    trip = closed_trips[i]
    last_sell = next(f for f in sorted(fills, key=lambda f: (f["time"], f["id"]), reverse=True)
                     if f["security_id"] == sid and f["side"] != "BUY" and f["time"] <= trip["exitAt"])
    rebuilt = {**{k: v for k, v in o.items() if k not in ("exiting", "adding", "partialPending")},
               "exitAt": trip["exitAt"][11:16], "exitPrice": last_sell["price"], "exitSpot": None, "pnl": trip["pnl"],
               "charges": trip["charges"], "rebuilt": NOTE}
    new_state = copy.deepcopy(state)
    new_state["open"] = None
    new_state["closed"] = list(new_state.get("closed", [])) + [rebuilt]
    pnls = [t.get("pnl") for t in new_state["closed"]]
    out.update(exitAt=rebuilt["exitAt"], exitPrice=rebuilt["exitPrice"], pnl=rebuilt["pnl"])
    if any(p is None for p in pnls):
        out["why"] = "another closed trade that day has no P&L"
        return out
    out["total"] = round(sum(pnls), 2)
    if abs(out["total"] - realized) > TOLERANCE:
        out["why"] = f"closed trades add up to {out['total']:,.2f}, the account realized {realized:,.2f}"
        return out
    new_summary = None
    if summary is not None:
        new_summary = {**summary, "wins": sum(1 for p in pnls if p > 0), "losses": sum(1 for p in pnls if p < 0)}
    out.update(ok=True, state=new_state, summary=new_summary)
    return out


def _match(trips, sid, entry_at, used):
    """Index of the first unused closed trip of security sid that started at or after entry_at ("HH:MM")."""
    for i, t in enumerate(trips):
        if i not in used and t["securityId"] == sid and t["entryAt"][11:16] >= (entry_at or "00:00"):
            return i
    return None


def line(p):
    head = f"{p['day']}  {p['trade']}"
    if p["exitAt"]:
        head += f"\n    rebuilt exit {p['exitAt']} @ {p['exitPrice']}  P&L {p['pnl']:,.2f}"
    head += f"\n    closed trades total {p['total'] if p['total'] is not None else '-'}  account realized {p['realized']:,.2f}"
    if p["summary"]:
        head += f"\n    summary wins / losses -> {p['summary']['wins']} / {p['summary']['losses']}"
    return head + ("\n    OK" if p["ok"] else f"\n    REFUSED: {p['why']}")


def main():
    ap = argparse.ArgumentParser(description="Repair Trending OI Algo days left open by the 15:15 square-off bug")
    ap.add_argument("--dry-run", action="store_true", help="print what would change, write nothing")
    ap.add_argument("--account", default="Trending OI Algo", help="paper account name (every capital period)")
    a = ap.parse_args()

    from envfile import load_env_file
    from store import IST, PaperPgStore, PgStore
    from toi_algo_store import PgToiStore
    load_env_file(os.path.join(HERE, ".env.local"))
    PgStore.init_schema = lambda self: None  # the backend made the tables; this script never changes the schema
    pg = PgStore(os.environ["DATABASE_URL"])
    paper, toi = PaperPgStore(pg), PgToiStore(pg)
    now = datetime.now(IST)
    today = now.date().isoformat()
    accs = [x["id"] for x in paper.accounts() if x.get("name") == a.account]
    if not accs:
        sys.exit(f"no paper account named {a.account!r}")
    summaries = {r["day"]: r for r in toi.summaries("2000-01-01", today)}
    plans = []
    for day, state in toi.states_between("2000-01-01", today).items():
        if day >= today:
            continue  # only finished days
        fills = [f for acc in accs for f in paper.trades_between(acc, day, day)]
        realized = sum(r["realized"] for acc in accs for r in paper.day_summary(acc, day, day))
        p = plan_day(day, state, summaries.get(day), fills, realized)
        if p:
            plans.append((p, state))
    if not plans:
        print("Nothing to repair: no finished day has an open trade left in its state.")
        return
    for p, _ in plans:
        print(line(p) + "\n")
    ok = [(p, st) for p, st in plans if p["ok"]]
    print(f"{len(ok)} day(s) to repair, {len(plans) - len(ok)} refused.")
    if a.dry_run or not ok:
        print("Dry run: nothing written." if a.dry_run else "Nothing written.")
        return
    backup_dir = os.path.join(HERE, "data", "backups")
    os.makedirs(backup_dir, exist_ok=True)
    path = os.path.join(backup_dir, f"toi_backfill_{now:%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump([{"day": p["day"], "state": st, "summary": summaries.get(p["day"])} for p, st in ok], f, default=str, indent=1)
    print(f"Backup of the rows to be changed: {path}")
    for p, _ in ok:
        toi.save_state(p["day"], p["state"], now)
        if p["summary"]:
            toi.save_summary({**p["summary"], "updated_at": now})
        print(f"{p['day']}: repaired")


if __name__ == "__main__":
    main()
