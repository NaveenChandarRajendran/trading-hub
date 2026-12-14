"""
scripts/fetch_toi_scenario.py - one-off: saves one day of Dhan 1-minute history as a test fixture for the Trending OI
algos' scenario / golden tests (test_toi_tight.py). NOT part of pytest. Read-only market data: no orders.

    python scripts/fetch_toi_scenario.py --day 2026-12-14 --expiry 2026-12-15 --strikes 25700-26200 --warm-from 2026-12-11

    python scripts/fetch_toi_scenario.py --day 2026-12-14 --expiry 2026-12-15 --from-db

Saves backend/fixtures/scenarios/toi_<day>.json:
    {"day", "expiry", "lotSize", "warmFrom", "index": [1-min candles from warmFrom], "future": {"expiry", "candles"},
     "options": {"<strike>-<CE|PE>": [1-min candles]}}
Candles are candles.parse_intraday rows ({time (epoch s), open, high, low, close, volume?}). The fixture holds prices
only: no token, client id, account or security ids. Run it before the option expiry leaves Dhan's instrument list.
It uses the Dhan token in backend/.env.local.

--from-db instead reads our own Postgres (DATABASE_URL, a read-only session) and saves toi_<day>_db.json: that day's
NIFTY Trending OI snapshots of the expiry (toi_snapshot, as tracker.view gives them), the Trending OI Algo's locked
levels and its decision log (type, time, message) for reference. No account ids, no fills.
"""
import argparse
import json
import os
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--day", required=True, help="YYYY-MM-DD")
    ap.add_argument("--expiry", required=True, help="option expiry YYYY-MM-DD")
    ap.add_argument("--strikes", default="25700-26200", help="first-last strike (every listed strike in between)")
    ap.add_argument("--warm-from", default="", help="YYYY-MM-DD: index / future history from this session on (indicator warm-up)")
    ap.add_argument("--from-db", action="store_true", help="save our own Trending OI snapshots / levels / log instead")
    a = ap.parse_args()
    if a.from_db:
        return from_db(a.day, a.expiry)

    from candles import parse_intraday
    from dhan_client import DhanClient
    from envfile import load_env_file
    from instruments import OptionInstruments
    from toi_algo_data import vwap_future

    load_env_file(os.path.join(HERE, ".env.local"))
    client = DhanClient()
    inst = OptionInstruments(os.path.join(HERE, "data", "option_instruments.json"))
    window = (f"{a.day} 09:00:00", f"{date.fromisoformat(a.day) + timedelta(days=1)} 09:00:00")  # toDate is exclusive
    lo, hi = (float(x) for x in a.strikes.split("-"))
    warm = (f"{a.warm_from} 09:00:00", window[1]) if a.warm_from else window  # previous session(s) + the day

    out = {"day": a.day, "expiry": a.expiry, "warmFrom": a.warm_from or a.day,
           "index": parse_intraday(client.intraday("NIFTY", *warm))}
    print(f"index: {len(out['index'])} candles")
    fut = vwap_future(inst.futures(), date.fromisoformat(a.day))
    if fut:
        out["future"] = {"expiry": fut["expiry"],
                         "candles": parse_intraday(client.intraday("NIFTY", *warm, future_id=fut["securityId"]))}
        print(f"future {fut['expiry']}: {len(out['future']['candles'])} candles")
    out["options"], lot = {}, None
    for row in inst.chain("NIFTY", a.expiry):
        if not lo <= row["strike"] <= hi:
            continue
        for side in ("CE", "PE"):
            leg = row.get(side.lower())
            if not leg:
                continue
            lot = lot or leg.get("lotSize")
            rows = parse_intraday(client.intraday("NIFTY", *window, option_id=leg["securityId"]))
            out["options"][f"{row['strike']:g}-{side}"] = rows
            print(f"{row['strike']:g} {side}: {len(rows)} candles")
    out["lotSize"] = lot
    path = os.path.join(HERE, "fixtures", "scenarios", f"toi_{a.day}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"saved {path} ({os.path.getsize(path) // 1024} KB, {len(out['options'])} options)")


def from_db(day, expiry):
    import psycopg2

    from envfile import load_env_file
    from store import IST, SNAP_FIELDS
    load_env_file(os.path.join(HERE, ".env.local"))
    con = psycopg2.connect(os.environ["DATABASE_URL"])
    con.set_session(readonly=True)
    cur = con.cursor()
    cur.execute("SELECT ts, spot, strikes_used, call_chg, put_chg, call_ltp, put_ltp, call_ltp_chg, put_ltp_chg "
                "FROM toi_snapshot WHERE symbol='NIFTY' AND expiry=%s AND ts >= %s::date AND ts < %s::date + 1 ORDER BY ts",
                (expiry, day, day))
    snaps = [{"ts": r[0].astimezone(IST).strftime("%Y-%m-%d %H:%M"), **dict(zip(SNAP_FIELDS, r[1:]))} for r in cur.fetchall()]
    cur.execute("SELECT state FROM toi_algo_state WHERE trade_date=%s", (day,))
    st = (cur.fetchone() or [{}])[0] or {}
    cur.execute("SELECT ts, type, message FROM toi_algo_events WHERE trade_date=%s ORDER BY id", (day,))
    log = [{"time": r[0].astimezone(IST).strftime("%H:%M:%S"), "type": r[1], "message": r[2]} for r in cur.fetchall()]
    out = {"day": day, "expiry": expiry, "snapshots": snaps, "levels": st.get("levels"), "levelsAt": st.get("levelsAt"),
           "log": log}
    path = os.path.join(HERE, "fixtures", "scenarios", f"toi_{day}_db.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"), default=str)
    print(f"saved {path}: {len(snaps)} snapshots, levels {st.get('levels')}, {len(log)} log lines")


if __name__ == "__main__":
    main()
