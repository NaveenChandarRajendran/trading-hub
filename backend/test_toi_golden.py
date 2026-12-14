"""Golden test: 2026-12-14 replayed through the CLASSIC Trending OI Algo (toi_algo_replay.py: the real
toi_algo_service.ToiAlgoService on saved 1-minute history) must give exactly the decision log in
fixtures/scenarios/toi_2026-12-14_golden_classic.json. That file is the classic algo's behaviour on naveen-dev before
the Tight Exits work (e4cb5ea): regenerated from a clean checkout of e4cb5ea, byte-identical. Nothing for Tight Exits
may change it (ADR 0019: the classic algo's code is untouched).
"""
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
