"""
scripts/fetch_toi_scenario.py - one-off: saves one day of Dhan 1-minute history as a test fixture for the Trending OI
algos' scenario / golden tests (test_toi_tight.py). NOT part of pytest. Read-only market data: no orders.

    python scripts/fetch_toi_scenario.py --day 2026-12-14 --expiry 2026-12-15 --strikes 25700-26200

Saves backend/fixtures/scenarios/toi_<day>.json:
    {"day", "expiry", "lotSize", "index": [1-min candles], "future": {"expiry", "candles"},
     "options": {"<strike>-<CE|PE>": [1-min candles]}}
Candles are candles.parse_intraday rows ({time (epoch s), open, high, low, close, volume?}). The fixture holds prices
only: no token, client id, account or security ids. Run it before the option expiry leaves Dhan's instrument list.
It uses the Dhan token in backend/.env.local.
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
    a = ap.parse_args()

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

    out = {"day": a.day, "expiry": a.expiry, "index": parse_intraday(client.intraday("NIFTY", *window))}
    print(f"index: {len(out['index'])} candles")
    fut = vwap_future(inst.futures(), date.fromisoformat(a.day))
    if fut:
        out["future"] = {"expiry": fut["expiry"],
                         "candles": parse_intraday(client.intraday("NIFTY", *window, future_id=fut["securityId"]))}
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


if __name__ == "__main__":
    main()
