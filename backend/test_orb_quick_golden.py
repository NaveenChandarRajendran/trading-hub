"""Golden test: ORB Quick's rules (orb_quick_logic.replay_day, the same functions live uses) over 2026-12-14 (NIFTY and
the 25,700-26,200 options of the 15-Dec expiry, fixtures/scenarios/toi_2026-12-14.json) must give exactly the trades
and decision log in fixtures/scenarios/orb_quick_golden.json, recorded from the code as on naveen-dev before the Tight
Exits work (e4cb5ea; the ORB Quick files are identical to it). Re-record only for an intended ORB Quick change:
RECORD_GOLDEN=1 python -m pytest test_orb_quick_golden.py."""
import json
import os
from datetime import datetime

import orb_quick_config as cfg
from orb_quick_logic import replay_day
from store import IST

HERE = os.path.dirname(os.path.abspath(__file__))
SCEN = os.path.join(HERE, "fixtures", "scenarios")


def test_orb_quick_replay_is_unchanged():
    with open(os.path.join(SCEN, "toi_2026-12-14.json"), encoding="utf-8") as f:
        px = json.load(f)
    day = px["day"]
    candles = [c for c in px["index"] if datetime.fromtimestamp(c["time"], IST).date().isoformat() == day]
    opts = {k: {c["time"]: c for c in v} for k, v in px["options"].items()}
    strikes = sorted({float(k.split("-")[0]) for k in opts})
    trades, events = replay_day(candles, cfg.merged(), lambda strike, side: opts.get(f"{float(strike):g}-{side}", {}),
                                strikes, px["lotSize"], px["expiry"])
    got = json.loads(json.dumps({"trades": trades, "events": events}, default=str))
    path = os.path.join(SCEN, "orb_quick_golden.json")
    if os.getenv("RECORD_GOLDEN"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(got, f, indent=0)
    with open(path, encoding="utf-8") as f:
        golden = json.load(f)
    assert got == golden
