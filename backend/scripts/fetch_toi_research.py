"""
scripts/fetch_toi_research.py - one-off: caches what the Nov-Dec 2026 Trending OI replay needs (scripts/toi_research.py).
NOT part of pytest. Read-only: Dhan market data (no orders) and a read-only session on our Postgres.

    python scripts/fetch_toi_research.py --from 2026-11-12 --to 2026-12-14

Writes backend/data/research/toi/<day>.json (data/ is never committed), per day:
  index     NIFTY 1-minute candles (Dhan /charts/intraday)
  options   {"<strike>-<CE|PE>": [1-minute candles]} of the option expiry the algo traded that day (the nearest weekly;
            the next weekly on an expiry day), stitched from Dhan's expired-options data (/charts/rollingoption):
            it answers by ATM offset (ATM-10 .. ATM+10), each candle with its actual strike, so a fixed strike's
            minutes are collected from whichever offset held it. No price is estimated here.
  expiry    that option expiry, lotSize
  candles   the Trending OI Algo's stored 3-minute candles (toi_algo_candles: OHLC, Supertrend, VWAP, RSI, Trending OI)
  snapshots our NIFTY Trending OI snapshots of the tracked expiry (toi_snapshot) - the rows the algo read
  levels    the levels it locked; state (its stored trades); log (its decision log); fills (its paper fills:
            time, side, qty, price, charges - no account or security ids)
Prices and our own records only: no token, client id or account data.
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
OUT = os.path.join(HERE, "data", "research", "toi")
OFFSETS = range(-10, 11)


def weekly_expiry(day):
    """The algo's option expiry: the nearest weekly (Tuesday), the next one on the expiry day itself. Returns
    (expiry date, Dhan expiryCode relative to `day`: 1 = nearest, 2 = next)."""
    d = date.fromisoformat(day)
    tue = d + timedelta(days=(1 - d.weekday()) % 7)
    return (tue + timedelta(days=7), 2) if tue == d else (tue, 1)


def rolling(client, day, side, offset, code):
    body = {"exchangeSegment": "NSE_FNO", "interval": "1", "securityId": 13, "instrument": "OPTIDX", "expiryFlag": "WEEK",
            "expiryCode": code, "strike": "ATM" if offset == 0 else f"ATM{offset:+d}",
            "drvOptionType": "CALL" if side == "CE" else "PUT",
            "requiredData": ["open", "high", "low", "close", "strike", "spot", "volume", "oi"],
            "fromDate": day, "toDate": (date.fromisoformat(day) + timedelta(days=1)).isoformat()}
    p = client._post("/charts/rollingoption", body, gap=0.3)
    d = (p.get("data") or p) if isinstance(p, dict) else {}
    s = d.get("ce" if side == "CE" else "pe") or {}
    ts = s.get("timestamp") or []
    return [{k: s[k][i] for k in ("open", "high", "low", "close", "strike", "spot", "volume", "oi") if k in s} | {"time": int(ts[i])}
            for i in range(len(ts))]


def fetch_day(client, cur, day):
    from candles import parse_intraday
    from store import IST
    expiry, code = weekly_expiry(day)
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    out = {"day": day, "expiry": expiry.isoformat(), "expiryCode": code, "lotSize": 65,
           "index": parse_intraday(client.intraday("NIFTY", f"{day} 09:00:00", f"{nxt} 09:00:00"))}
    stitched, seen = {}, 0
    for side in ("CE", "PE"):
        for off in OFFSETS:
            for c in rolling(client, day, side, off, code):
                seen += 1
                k = f"{float(c['strike']):g}-{side}"
                stitched.setdefault(k, {})[c["time"]] = {x: c[x] for x in ("time", "open", "high", "low", "close", "volume")}
    out["options"] = {k: [v[t] for t in sorted(v)] for k, v in sorted(stitched.items())}

    cur.execute("SELECT candle_start, open, high, low, close, supertrend, st_up, vwap, vwap_future, basis, rsi, toi_strength, "
                "toi_sentiment, no_trade FROM toi_algo_candles WHERE trade_date=%s ORDER BY candle_start", (day,))
    cols = ("open", "high", "low", "close", "supertrend", "st_up", "vwap", "vwap_future", "basis", "rsi", "toi_strength",
            "toi_sentiment", "no_trade")
    out["candles"] = [{"time": int(r[0].timestamp()), **dict(zip(cols, r[1:]))} for r in cur.fetchall()]
    cur.execute("SELECT expiry FROM toi_snapshot WHERE symbol='NIFTY' AND ts >= %s::date AND ts < %s::date GROUP BY expiry "
                "ORDER BY expiry LIMIT 1", (day, nxt))
    r = cur.fetchone()
    snap_exp = str(r[0])[:10] if r else None
    cur.execute("SELECT ts, spot, strikes_used, call_chg, put_chg, call_ltp, put_ltp, call_ltp_chg, put_ltp_chg FROM toi_snapshot "
                "WHERE symbol='NIFTY' AND expiry=%s AND ts >= %s::date AND ts < %s::date ORDER BY ts", (snap_exp, day, nxt))
    from store import SNAP_FIELDS
    out["snapshotExpiry"] = snap_exp
    out["snapshots"] = [{"ts": x[0].astimezone(IST).strftime("%Y-%m-%d %H:%M"), **dict(zip(SNAP_FIELDS, x[1:]))} for x in cur.fetchall()]
    cur.execute("SELECT state FROM toi_algo_state WHERE trade_date=%s", (day,))
    st = (cur.fetchone() or [None])[0] or {}
    out["levels"], out["state"] = st.get("levels"), {k: st.get(k) for k in ("trades", "closed", "open", "stopped", "levels")}
    cur.execute("SELECT ts, type, side, message FROM toi_algo_events WHERE trade_date=%s ORDER BY id", (day,))
    out["log"] = [{"time": x[0].astimezone(IST).strftime("%H:%M:%S"), "type": x[1], "side": x[2], "message": x[3]} for x in cur.fetchall()]
    cur.execute("SELECT t.traded_at, t.side, t.qty, t.price, t.brokerage + t.stt + t.transaction + t.sebi + t.stamp + t.gst, "
                "o.setup, o.reason FROM pt_trades t JOIN pt_accounts a ON a.id = t.account_id "
                "LEFT JOIN pt_orders o ON o.id = t.order_id AND o.account_id = t.account_id "
                "WHERE a.name = 'Trending OI Algo' AND t.trade_date=%s ORDER BY t.traded_at, t.id", (day,))
    out["fills"] = [{"time": x[0].astimezone(IST).strftime("%H:%M:%S"), "side": x[1], "qty": x[2], "price": x[3],
                     "charges": round(x[4], 2), "setup": x[5] or "", "reason": x[6] or ""} for x in cur.fetchall()]
    return out, seen


def main():
    ap = argparse.ArgumentParser(description="Cache Nov-Dec 2026 Trending OI replay data (read-only)")
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--force", action="store_true", help="fetch days already cached again")
    ap.add_argument("--rebuild", default="", help="DAY:WARM_FROM - also save the index / VWAP future history to recompute DAY")
    a = ap.parse_args()
    if a.rebuild:
        return fetch_rebuild(*a.rebuild.split(":"))
    import psycopg2

    from dhan_client import DhanClient
    from envfile import load_env_file
    from holidays import NSE_HOLIDAYS
    load_env_file(os.path.join(HERE, ".env.local"))
    con = psycopg2.connect(os.environ["DATABASE_URL"])
    con.set_session(readonly=True)
    cur = con.cursor()
    cur.execute("SELECT trade_date FROM toi_algo_state WHERE trade_date BETWEEN %s AND %s ORDER BY 1", (a.frm, a.to))
    days = [r[0].isoformat() for r in cur.fetchall()]
    os.makedirs(OUT, exist_ok=True)
    client = DhanClient()
    for day in days:
        path = os.path.join(OUT, f"{day}.json")
        if day in NSE_HOLIDAYS or (os.path.exists(path) and not a.force):
            print(f"{day}: {'holiday' if day in NSE_HOLIDAYS else 'cached'}")
            continue
        out, seen = fetch_day(client, cur, day)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"), default=str)
        print(f"{day}: expiry {out['expiry']} (code {out['expiryCode']}), index {len(out['index'])}, "
              f"{len(out['options'])} option strikes from {seen} rolling candles, {len(out['candles'])} stored candles, "
              f"{len(out['snapshots'])} snapshots, {len(out['fills'])} fills  [{datetime.now():%H:%M:%S}]")



def fetch_rebuild(day, warm_from):
    """--rebuild: the 1-minute history the algo's own indicator code needs to recompute a day's candles exactly as
    live (index from warm_from's session, the VWAP future with volume), saved as <day>_rebuild.json."""
    from candles import parse_intraday
    from dhan_client import DhanClient
    from envfile import load_env_file
    from instruments import OptionInstruments
    from toi_algo_data import vwap_future
    load_env_file(os.path.join(HERE, ".env.local"))
    client = DhanClient()
    inst = OptionInstruments(os.path.join(HERE, "data", "option_instruments.json"))
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    fut = vwap_future(inst.futures(), date.fromisoformat(day))
    out = {"day": day, "warmFrom": warm_from,
           "index": parse_intraday(client.intraday("NIFTY", f"{warm_from} 09:00:00", f"{nxt} 09:00:00")),
           "future": {"expiry": fut["expiry"],
                      "candles": parse_intraday(client.intraday("NIFTY", f"{warm_from} 09:00:00", f"{nxt} 09:00:00",
                                                                future_id=fut["securityId"]))}}
    path = os.path.join(OUT, f"{day}_rebuild.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"{day} rebuild: index {len(out['index'])}, future {fut['expiry']} {len(out['future']['candles'])} -> {path}")


if __name__ == "__main__":
    main()
