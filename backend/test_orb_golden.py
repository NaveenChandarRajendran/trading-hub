"""Golden test: the ORB Algo's rules (orb_replay.replay -> orb_logic.replay_day, the code live uses) over 16 days of
NIFTY 1-minute history (fixtures/scenarios/nifty_1m_2026-11-12_to_2026-12-14.json) must give exactly the trades in
fixtures/scenarios/orb_golden.json, recorded from the code as on naveen-dev before the Tight Exits work (e4cb5ea; the
ORB files are identical to it). Guards the ORB Algo against changes made for other algos. Re-record only for an
intended ORB change: RECORD_GOLDEN=1 python -m pytest test_orb_golden.py."""
import json
import os

from orb_replay import replay

HERE = os.path.dirname(os.path.abspath(__file__))
SCEN = os.path.join(HERE, "fixtures", "scenarios")


def test_orb_replay_is_unchanged():
    with open(os.path.join(SCEN, "nifty_1m_2026-11-12_to_2026-12-14.json"), encoding="utf-8") as f:
        days = json.load(f)["days"]
    got = json.loads(json.dumps(replay(days), default=str))
    path = os.path.join(SCEN, "orb_golden.json")
    if os.getenv("RECORD_GOLDEN"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(got, f, indent=0)
    with open(path, encoding="utf-8") as f:
        golden = json.load(f)
    assert got == golden
