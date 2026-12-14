"""scripts/backfill_toi_closed.plan_day: rebuild a trade left open by the 15:15 square-off bug from the paper fills,
matched by security id + time window (two trades a day), refuse a day whose P&L doesn't match, idempotent."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "scripts"))

from backfill_toi_closed import plan_day  # noqa: E402

DAY = "2026-11-30"


def fill(i, sid, side, qty, price, hms):
    return {"id": i, "order_id": i, "security_id": sid, "side": side, "qty": qty, "price": price, "value": qty * price,
            "charges": {"total": 10.0}, "time": f"{DAY}T{hms}+05:30", "date": DAY}


def open_trade(**kw):
    return {"side": "CE", "strike": 25750.0, "securityId": 47837, "entryAt": "09:57", "avg": 160.65, "lots": 1,
            "partials": 1, "booked": 3201.25, "exiting": True, **kw}


# 30-Nov: entry 2 lots @ 160.65, R1 partial 1 lot @ 209.90, the engine's 15:15 square-off of the last lot @ 272.25
FILLS = [fill(1, 47837, "BUY", 130, 160.65, "09:57:10"), fill(2, 47837, "SELL", 65, 209.9, "12:11:17"),
         fill(3, 47837, "SELL", 65, 272.25, "15:15:00")]
SUMMARY = {"day": DAY, "trades": 1, "wins": 0, "losses": 0, "adds": 0, "partials": 0, "gross_pnl": 10455.25,
           "charges": 140.09, "net_pnl": 10315.16}


def test_rebuilds_the_square_off_trade_and_recounts_the_summary():
    st = {"day": DAY, "trades": 1, "open": open_trade(), "closed": []}
    p = plan_day(DAY, st, SUMMARY, FILLS, 10455.25)
    assert p["ok"], p["why"]
    t = p["state"]["closed"][0]
    assert (t["exitAt"], t["exitPrice"], t["pnl"]) == ("15:15", 272.25, 10455.25)  # the last sale; P&L of both sales
    assert "exiting" not in t and t["rebuilt"] and p["state"]["open"] is None
    assert (p["summary"]["wins"], p["summary"]["losses"], p["summary"]["net_pnl"]) == (1, 0, 10315.16)
    assert st["open"] is not None  # the input is not changed
    assert plan_day(DAY, p["state"], p["summary"], FILLS, 10455.25) is None  # idempotent: nothing left to do


def test_two_trades_a_day_are_matched_by_option_and_time():
    first = {"side": "PE", "strike": 25900.0, "securityId": 900, "entryAt": "10:00", "pnl": -650.0}
    fills = [fill(1, 900, "BUY", 65, 100.0, "10:00:10"), fill(2, 900, "SELL", 65, 90.0, "10:30:00"),
             fill(3, 900, "BUY", 65, 95.0, "13:00:10"), fill(4, 900, "SELL", 65, 120.0, "15:15:00")]
    st = {"day": DAY, "open": open_trade(side="PE", strike=25900.0, securityId=900, entryAt="13:00", avg=95.0, booked=0),
          "closed": [first]}
    p = plan_day(DAY, st, {**SUMMARY, "trades": 2}, fills, -650.0 + 1625.0)
    assert p["ok"], p["why"]
    assert p["pnl"] == 1625.0 and p["exitAt"] == "15:15"  # the second round trip, not the first or the day total
    assert (p["summary"]["wins"], p["summary"]["losses"]) == (1, 1)


def test_refuses_a_day_that_does_not_add_up_or_is_still_held():
    st = {"day": DAY, "open": open_trade(), "closed": []}
    bad = plan_day(DAY, st, SUMMARY, FILLS, 9000.0)
    assert not bad["ok"] and "account realized 9,000.00" in bad["why"] and bad["state"] is None
    held = plan_day(DAY, st, SUMMARY, FILLS[:2], 3201.25)
    assert not held["ok"] and "still held" in held["why"]
    assert plan_day(DAY, {"open": None, "closed": []}, SUMMARY, FILLS, 0.0) is None
