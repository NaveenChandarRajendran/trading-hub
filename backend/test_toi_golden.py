"""Golden test: 2026-12-14 replayed through the CLASSIC Trending OI profile (toi_algo_replay.py: the real service on
saved 1-minute history) must give exactly the decision log recorded in fixtures/scenarios/
toi_2026-12-14_golden_classic.json. Recorded after the 15:15 square-off fix (14-Dec-2026); any later change to the
classic algo's behaviour - entries, adds, exits, messages - shows up here."""
import json
import os

from toi_algo_replay import SCEN, Replay

DAY = "2026-12-14"


def test_classic_profile_replays_14_dec_exactly_as_recorded():
    with open(os.path.join(SCEN, f"toi_{DAY}_golden_classic.json"), encoding="utf-8") as f:
        golden = json.load(f)
    r = Replay(DAY).run()
    try:
        got = r.events()
        assert len(got) == len(golden)
        for i, (g, e) in enumerate(zip(got, golden)):
            assert g == e, f"event {i} differs"
        trades = r.svc.state["closed"]
        assert len(trades) == 1 and trades[0]["side"] == "PE" and trades[0]["strike"] == 26000.0
    finally:
        r.close()
