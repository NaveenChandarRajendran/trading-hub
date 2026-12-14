"""
toi_algo_replay.py - one past day through the real Trending OI service (toi_algo_service.ToiAlgoService: the same rules,
paper broker and records as live), driven by saved 1-minute history instead of the live feed. Read-only: a throwaway
paper store in a temp folder, no Dhan, no database. Used by the classic-profile golden test and the Tight Exits
scenario test (test_toi_tight.py); also runnable:

    python toi_algo_replay.py --day 2026-12-14                  # the decision log of the classic profile

Inputs (fixtures/scenarios/, saved by scripts/fetch_toi_scenario.py):
  toi_<day>.json     NIFTY index + VWAP future 1-minute candles (from an earlier session, for the indicators' warm-up),
                     the day's options of one expiry
  toi_<day>_db.json  our Trending OI snapshots of that expiry (rows rebuilt with calc.py as the page shows them at each
                     minute), the locked levels

How a minute is played (approximation of the tick stream; the candles are exact):
  hh:mm:00 open, :20 / :35 the high and low (low first on an up candle), :50 close - an index tick each, with the
  watched options' books at their own open / extremes / close (bid / ask = price -/+ 0.05); the timer runs at :00 and
  :10 (a closed candle is evaluated 10 s after it closes, as live). The VWAP future's candles go straight into the
  algo's minute table. The option chain (liquidity) has every strike liquid at its last close; delta comes from the
  fallback (no greeks in history).
"""
import argparse
import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta

from calc import build_rows, select_for_interval
from store import IST, PaperJsonStore
from toi_algo_service import ToiAlgoService, ToiData
from toi_algo_store import MemoryToiStore

HERE = os.path.dirname(os.path.abspath(__file__))
SCEN = os.path.join(HERE, "fixtures", "scenarios")
FUT_ID = 9000001


def load(day):
    with open(os.path.join(SCEN, f"toi_{day}.json"), encoding="utf-8") as f:
        px = json.load(f)
    with open(os.path.join(SCEN, f"toi_{day}_db.json"), encoding="utf-8") as f:
        db = json.load(f)
    return px, db


def sid_of(strike, side):
    return int(strike) * 10 + (1 if side == "CE" else 2)


class Instruments:
    def __init__(self, expiry, keys, lot):
        self.expiry, self.lot = expiry, lot
        self.rows = {}
        for key in keys:
            k, side = key.split("-")
            self.rows.setdefault(float(k), {})[side] = sid_of(k, side)

    def get(self, s):
        strike, side = s // 10, "CE" if s % 10 == 1 else "PE"
        return {"securityId": s, "symbol": "NIFTY", "expiry": self.expiry, "strike": float(strike), "optionType": side,
                "lotSize": self.lot, "tickSize": 0.05, "name": f"NIFTY {self.expiry} {strike} {side}"}

    def expiries(self, symbol, today=None):
        return [self.expiry]

    def chain(self, symbol, expiry):
        return [{"strike": k, "ce": self.get(v["CE"]) if "CE" in v else None, "pe": self.get(v["PE"]) if "PE" in v else None}
                for k, v in sorted(self.rows.items())]


class Paper:
    """What the service needs of the paper service: the feed listeners and the subscription call."""

    def __init__(self):
        self.listeners, self.keys = [], {}

    def set_feed_keys(self, owner, keys):
        self.keys[owner] = set(keys)


class Replay:
    def __init__(self, day, settings=None, make=None, store=None, toi_store=None, data=None, path="updown", stored=False):
        """settings: overrides saved in the algo's settings store (as the page would); make(**kw) -> service
        (default ToiAlgoService) so another profile can be replayed on the same harness; store: share another replay's
        paper store (two algos' accounts side by side); toi_store: the algo's records store (default in memory).
        data: (prices, records) instead of the fixtures (scripts/toi_research.py); path: how a minute is walked -
        "updown" (low first on an up candle, the golden test's) or "nearer" (open -> the extreme nearer the open ->
        the other extreme -> close); stored: decide on the algo's stored 3-minute candles and indicator values
        (records["candles"], toi_algo_candles) instead of computing them from the 1-minute history."""
        self.px, self.db = data if data is not None else load(day)
        self.path, self.stored = path, stored
        self.day, self.expiry = day, self.px["expiry"]
        self.now = datetime.fromisoformat(f"{day}T09:14:00").replace(tzinfo=IST)
        self.tmp = tempfile.mkdtemp()
        self.store = store or PaperJsonStore(self.tmp)
        self.toi = toi_store or MemoryToiStore()
        if settings:
            self.toi.save_settings(dict(settings), self.now)
        self.inst = Instruments(self.expiry, self.px["options"], self.px.get("lotSize") or 65)
        self.opt = {sid_of(*k.split("-")): {c["time"]: c for c in rows} for k, rows in self.px["options"].items()}
        start = int(self.now.replace(hour=9, minute=15).timestamp())
        end = int(self.now.replace(hour=15, minute=30).timestamp())
        self.index = [c for c in self.px["index"] if start <= c["time"] < end]
        warm = [] if stored else [c for c in self.px["index"] if c["time"] < start]
        fut = self.px.get("future") or {"expiry": None, "candles": []}
        self.fut = {} if stored else {c["time"]: c for c in fut["candles"]}
        fut_warm = [c for t, c in sorted(self.fut.items()) if t < start]
        self.last_close = {}
        data = ToiData(expiries=lambda: [self.expiry], chain=self.chain, trending_rows=self.trending_rows,
                       intraday=lambda: [dict(c) for c in warm], future_intraday=lambda s: [dict(c) for c in fut_warm],
                       futures=lambda: [{"securityId": FUT_ID, "symbol": "NIFTY", "expiry": fut["expiry"]}] if fut["expiry"] else [],
                       levels=lambda d: dict(self.db["levels"]) if self.db.get("levels") else None,
                       token_expired=lambda: False)
        kw = dict(store=self.store, toi_store=self.toi, paper=Paper(), instruments=self.inst, data=data,
                  clock=lambda: self.now, mode="paper", holidays=set())
        self.svc = (make or ToiAlgoService)(**kw)
        if stored:
            self.svc.indicators = self.stored_indicators

    def stored_indicators(self, end):
        """The live algo's own 3-minute candle and indicator values (toi_algo_candles) for the candle ending at `end`,
        or None when it wasn't stored (that candle is then not evaluated, as a missing live candle)."""
        e = int(end.timestamp())
        step = int(self.svc.settings()["candleMin"]) * 60
        rows = [c for c in self.db["candles"] if c["time"] < e]
        if not rows or rows[-1]["time"] != e - step:
            return None
        five = [{k: c[k] for k in ("time", "open", "high", "low", "close")} for c in rows]
        last = rows[-1]
        st = {"value": last["supertrend"], "up": last["st_up"]} if last["supertrend"] is not None else None
        return {"five": five, "candle": five[-1], "st": st, "rsi": last["rsi"], "vwapFuture": last["vwap_future"],
                "basis": last["basis"], "vwap": last["vwap"]}

    def walk(self, c):
        """The four prices of a minute in order: open, two extremes, close (see path)."""
        if self.path == "nearer":
            first = "high" if abs(c["high"] - c["open"]) <= abs(c["open"] - c["low"]) else "low"
        else:
            first = "low" if c["close"] >= c["open"] else "high"
        return ["open", first, "low" if first == "high" else "high", "close"]

    # ---------------------------------------------------------------- data callbacks
    def chain(self, expiry):
        oc = {}
        for k, sides in self.inst.rows.items():
            oc[k] = {}
            for side, s in sides.items():
                ltp = self.last_close.get(s, 0.0)
                oc[k][side.lower()] = {"oi": 100000, "volume": 100000, "last_price": ltp,
                                       "top_bid_price": max(0.05, ltp - 0.05), "top_ask_price": ltp + 0.05}
        return {"spot": self.svc.spot, "lotSize": self.inst.lot, "oc": oc}

    def trending_rows(self, interval):
        """The Trending OI rows as the page shows them now (snapshots taken at hh:mm:03), newest first."""
        cut = (self.now - timedelta(seconds=3)).strftime("%Y-%m-%d %H:%M")
        snaps = [s for s in self.db["snapshots"] if s["ts"] <= cut]
        rows = build_rows(select_for_interval(snaps, interval)[0])
        return list(reversed(rows))

    # ---------------------------------------------------------------- the day
    def run(self, until="15:36"):
        stop = datetime.fromisoformat(f"{self.day}T{until}:00").replace(tzinfo=IST)
        self.at(self.now)  # 09:14: the day starts (history warm-up)
        for c in self.index:
            t0 = datetime.fromtimestamp(c["time"], IST)
            if t0 >= stop:
                break
            if c["time"] in self.fut:
                self.svc.fut_minutes[c["time"]] = dict(self.fut[c["time"]])
            path = list(zip(self.walk(c), (0, 20, 35, 50)))
            for i, (field, sec) in enumerate(path):
                self.now = t0 + timedelta(seconds=sec)
                self.books(c["time"], i, field)
                self.svc.on_packet({"kind": "ticker", "segment": "IDX_I", "security_id": 13, "ltp": c[field]}, self.now)
                if sec == 0:
                    self.at(self.now)
                    self.at(t0 + timedelta(seconds=10))
                    self.now = t0
        t = self.now
        while t < stop:  # after the last candle: the timer (square-off checks, the 15:35 summary)
            t += timedelta(seconds=30)
            self.at(t)
        return self

    def at(self, t):
        self.now = t
        self.svc.tick(t)

    def books(self, minute, i, index_field=None):
        """The watched options' books at the i-th point of their minute candle. "nearer" path: paired with the index
        (a CE at its high when NIFTY is at its high, a PE at its low); "updown": each option's own walk."""
        for s in list(self.svc.watch_ids):
            c = self.opt.get(s, {}).get(minute)
            if not c:
                continue
            if self.path == "nearer" and index_field:
                ce = s % 10 == 1
                field = index_field if ce or index_field in ("open", "close") else ("low" if index_field == "high" else "high")
                p = c[field]
            else:
                p = c[self.walk(c)[i]]
            self.last_close[s] = c["close"] if i == 3 else p
            depth = [{"bid_qty": 5000, "ask_qty": 5000, "bid_orders": 1, "ask_orders": 1,
                      "bid_price": max(0.05, round(p - 0.05, 2)), "ask_price": round(p + 0.05, 2)}]
            depth += [{"bid_qty": 0, "ask_qty": 0, "bid_orders": 0, "ask_orders": 0, "bid_price": 0, "ask_price": 0}] * 4
            self.svc.on_packet({"kind": "full", "segment": "NSE_FNO", "security_id": s, "ltp": p, "oi": 1, "volume": 1,
                                "close": 0, "depth": depth}, self.now)

    def events(self, skip=("heartbeat",)):
        """[{time, type, side, message}] of the decision log (the heartbeat left out: it repeats the time)."""
        return [{"time": datetime.fromisoformat(e["ts"]).strftime("%H:%M:%S") if isinstance(e["ts"], str)
                 else e["ts"].strftime("%H:%M:%S"), "type": e["type"], "side": e.get("side"), "message": e["message"]}
                for e in self.toi.events(self.day) if e["type"] not in skip]

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="Replay one day through the Trending OI service")
    ap.add_argument("--day", required=True)
    ap.add_argument("--write-golden", action="store_true", help="save the classic event list as the golden file")
    a = ap.parse_args()
    r = Replay(a.day).run()
    evs = r.events()
    for e in evs:
        print(e["time"], e["type"], e["side"] or "", e["message"])
    if a.write_golden:
        path = os.path.join(SCEN, f"toi_{a.day}_golden_classic.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(evs, f, indent=0, ensure_ascii=False)
        print("saved", path)
    r.close()


if __name__ == "__main__":
    main()
