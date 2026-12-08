"""
orb_quick_replay.py - ORB Quick's rules (orb_quick_logic.replay_day, the same code as live) over one past day of Dhan
1-minute history: NIFTY index candles for the signals and the chosen options' candles for the premium. Read-only market
data: no orders, no database. It runs the day twice, with the 5-point breakout buffer (now) and without it (before
8-Dec-2026, ADR 0017), and prints both trade lists side by side.

    python orb_quick_replay.py --day 2026-12-07
    python orb_quick_replay.py --day 2026-12-07 --buffers 0,5,10

Limits:
- Exits are judged on 1-minute option highs and lows, not ticks. When the target and the stop both fall inside one
  minute, the stop is taken (the cautious choice). Entries fill at the next minute's open, exits at the target / stop
  level or the 15:25 close. Live, the paper engine fills at the ask / bid.
- Only days whose option expiry is still in Dhan's instrument list can be replayed: the option security IDs come from
  it (today's list holds today's and later expiries).
- It uses the Dhan token in backend/.env.local. A day is a few history calls (the index, plus 1–2 options per trade
  and rule), cached in data/orb_quick_history/.
"""
import argparse
import json
import os
from datetime import date, timedelta

import orb_quick_config as cfg
from algo_logic import round_trip_charges
from orb_quick_logic import fmt, replay_day
from toi_algo_data import option_expiry

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "data", "orb_quick_history")
NL = chr(10)


def cached(name, fetch):
    path = os.path.join(CACHE, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    rows = fetch()
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    return rows


def run(day, buffers, client, instruments, log=print):
    """{buffer: (trades with charges / net, events)} for one day, plus the expiry used."""
    from candles import parse_intraday
    d = date.fromisoformat(day)
    window = (f"{day} 09:00:00", f"{d + timedelta(days=1)} 09:00:00")
    spot = cached(f"NIFTY-{day}.json", lambda: parse_intraday(client.intraday("NIFTY", *window)))
    spot = [c for c in spot if c["time"] and str(day) == _day(c["time"])]
    if not spot:
        raise SystemExit(f"No NIFTY 1-minute candles for {day} (a holiday or weekend?)")
    expiry = option_expiry(instruments.expiries("NIFTY", day), d)
    if not expiry:
        raise SystemExit(f"No NIFTY expiry after {day} in Dhan's instrument list")
    rows = instruments.chain("NIFTY", expiry)
    if not rows:
        raise SystemExit(f"Expiry {expiry} is no longer in Dhan's instrument list: {day} can't be replayed")
    ids = {(float(r["strike"]), t): (r[t.lower()] or {}).get("securityId") for r in rows for t in ("CE", "PE")}
    lot = next((r[t]["lotSize"] for r in rows for t in ("ce", "pe") if r[t]), 65)

    def option_candles(strike, side):
        sid = ids.get((float(strike), side))
        if not sid:
            return {}
        log(f"  option history: NIFTY {fmt(strike)} {side} ({expiry}), id {sid}")
        got = cached(f"OPT-{sid}-{day}.json", lambda: parse_intraday(client.intraday("NIFTY", *window, option_id=sid)))
        return {c["time"]: c for c in got if _day(c["time"]) == day}

    out = {}
    for b in buffers:
        s = cfg.merged({"breakoutBufferPts": b})
        trades, events = replay_day(spot, s, option_candles, [k for k, _t in ids], lot, expiry)
        for t in trades:
            if t.get("exitPrice") is not None:
                t["charges"] = round_trip_charges(t["entryPrice"], t["exitPrice"], t["qty"])
                t["net"] = round(t["pnl"] - t["charges"], 2)
        out[b] = (trades, events)
    return out, expiry


def _day(epoch):
    from datetime import datetime
    from store import IST
    return datetime.fromtimestamp(epoch, IST).date().isoformat()


def table(buf, trades):
    head = f"Buffer {fmt(buf)} pts" + (" (before 8-Dec: any close beyond the level)" if not buf else " (the rule now)")
    lines = [head, "| Trade | Time | Side | Strike | Entry | Exit | Reason | Premium pts | Spot pts | Gross ₹ | Charges ₹ | Net ₹ |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    if not trades:
        lines.append("| no trade | | | | | | | | | | | |")
    for t in trades:
        lines.append(f"| {t['name']} | {t['entryAt']} → {t['exitAt']} | {t['side']} | {fmt(t['strike'])} | {fmt(t['entryPrice'])} | "
                     f"{fmt(t['exitPrice'])} | {t['exitReason']} | {fmt(t.get('premiumPts'))} | {fmt(t.get('points'))} | "
                     f"{fmt(t.get('pnl'))} | {fmt(t.get('charges'))} | {fmt(t.get('net'))} |")
    total = round(sum(t.get("net") or 0 for t in trades), 2)
    lines.append(f"Day net: ₹{fmt(total)} ({len(trades)} trade{'s' if len(trades) != 1 else ''})")
    return NL.join(lines)


def main():
    ap = argparse.ArgumentParser(description="ORB Quick replay of one day: the rule with and without the breakout buffer")
    ap.add_argument("--day", required=True, help="YYYY-MM-DD")
    ap.add_argument("--buffers", default=f"0,{cfg.BREAKOUT_BUFFER_POINTS:g}", help="comma-separated buffers in spot points")
    ap.add_argument("--log", action="store_true", help="also print each rule's decision log")
    a = ap.parse_args()
    from dhan_client import DhanClient
    from envfile import load_env_file
    from instruments import OptionInstruments
    load_env_file(os.path.join(HERE, ".env.local"))
    buffers = [float(x) for x in a.buffers.split(",")]
    res, expiry = run(a.day, buffers, DhanClient(), OptionInstruments(os.path.join(HERE, "data", "option_instruments.json")))
    print(f"{NL}ORB Quick replay {a.day} (NIFTY, expiry {expiry}, 4 lots, 1 ITM, premium +20 / −10){NL}")
    for b, (trades, events) in res.items():
        print(table(b, trades) + NL)
        if a.log:
            print(NL.join(f"  {e['time']} {e['kind']:<7} {e['trade']:<9} {e['message']}" for e in events) + NL)


if __name__ == "__main__":
    main()
