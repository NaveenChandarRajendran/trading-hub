"""The P&L diary (strategy_pnl.py + /api/strategies/{id|all}/pnl[/trades]): realised P&L per day from paper fills
(manual / algo) and options fills, charges and brokerage, closed trades, all strategies added up, private per user.
Routes run on the JSON store and, with TEST_DATABASE_URL, Postgres (test_growth_plans' env fixture)."""
import strategy_pnl as P
from test_growth_plans import closed_trade, env, strategy  # noqa: F401  (env is a fixture)

CH = {"brokerage": 20.0, "stt": 1.0, "transaction": 2.0, "sebi": 0.0, "stamp": 0.0, "gst": 3.6, "total": 26.6}


def fill(day, sid, side, qty, price, t="10:00:00", charges=CH):
    return {"id": f"{day}{t}{sid}{side}", "date": day, "security_id": sid, "side": side, "qty": qty, "price": price,
            "value": qty * price, "charges": charges, "time": f"{day}T{t}+05:30", "name": f"NIFTY {sid} CE"}


def ofill(day, realized, side="BUY", t="15:30:00", kind="close"):
    """An op_fills row as the options engine stores it (options_engine.Fill.to_dict)."""
    return {"id": f"OF{day}{t}{side}", "order_id": "B1", "security_id": 1, "side": side, "qty": 65, "price": 10.0, "value": 650.0,
            "charges": {**CH}, "time": f"{day}T{t}+05:30", "kind": kind, "realized": realized, "symbol": "NIFTY",
            "expiry": "2026-12-29", "strike": 24000.0, "optionType": "CE", "lotSize": 65, "slippageCapped": False,
            "segment": "NSE_FNO"}


def test_paper_days_gross_charges_brokerage_and_round_trips():
    fills = [fill("2026-12-01", 1, "BUY", 65, 100, "10:00:00"), fill("2026-12-01", 1, "SELL", 65, 110, "10:30:00"),
             fill("2026-12-01", 2, "BUY", 65, 50, "11:00:00"),  # still open at the end of the day
             fill("2026-12-02", 1, "BUY", 65, 100), fill("2026-12-02", 1, "SELL", 65, 90, "10:20:00")]
    rows = P.paper_days([{"date": "2026-12-01", "realized": 650.0}, {"date": "2026-12-02", "realized": -650.0}], fills)
    assert rows[0] == {"date": "2026-12-01", "gross": 650.0, "charges": 79.8, "brokerage": 60.0, "net": 570.2, "trades": 1, "fills": 3}
    assert (rows[1]["net"], rows[1]["trades"]) == (-703.2, 1)


def test_options_days_book_realised_on_the_closing_fills():
    rows = P.options_days([ofill("2026-12-01", 0.0, "SELL", "10:00:00", "open"), ofill("2026-12-29", 18000.0)])
    assert rows[0] == {"date": "2026-12-01", "gross": 0.0, "charges": 26.6, "brokerage": 20.0, "net": -26.6, "trades": 0, "fills": 1}
    assert (rows[1]["gross"], rows[1]["trades"]) == (18000.0, 1)


def test_merge_adds_up_per_date():
    a = [{"date": "2026-12-01", "gross": 100.0, "charges": 10.0, "brokerage": 5.0, "net": 90.0, "trades": 1, "fills": 2}]
    b = [{"date": "2026-12-01", "gross": -40.0, "charges": 4.0, "brokerage": 2.0, "net": -44.0, "trades": 1, "fills": 2},
         {"date": "2026-11-28", "gross": 10.0, "charges": 1.0, "brokerage": 1.0, "net": 9.0, "trades": 1, "fills": 2}]
    rows = P.merge(a, b)
    assert [r["date"] for r in rows] == ["2026-11-28", "2026-12-01"]
    assert (rows[1]["gross"], rows[1]["charges"], rows[1]["net"], rows[1]["trades"]) == (60.0, 14.0, 46.0, 2)


def test_trades_per_day():
    t = P.paper_trades([fill("2026-12-01", 1, "BUY", 65, 100), fill("2026-12-01", 1, "SELL", 65, 110, "10:30:00"),
                        fill("2026-12-01", 2, "BUY", 65, 50, "11:00:00")])["2026-12-01"]
    assert [(x["name"], x["open"], x["pnl"]) for x in t] == [("NIFTY 1 CE", False, 650.0), ("NIFTY 2 CE", True, None)]
    o = P.options_trades([ofill("2026-12-29", 18000.0)])["2026-12-29"][0]
    assert (o["name"], o["pnl"], o["net"], o["fillKind"]) == ("NIFTY 24,000 CE 2026-12-29", 18000.0, 17973.4, "close")


def test_routes_one_strategy_all_strategies_and_privacy(env):
    a, b, store, _clock = env
    manual = strategy(a, "ORB Manual", 100000)
    r = a.post("/api/strategies", json={"name": "Iron Condor", "capital": 500000, "kind": "options"})
    assert r.status_code == 200, r.text
    opts = r.json()["strategy"]
    accs = {x.get("strategy_id"): x["id"] for x in store.accounts()}
    closed_trade(store, accs[manual["id"]], 650.0, charge=20.0, day="2026-12-01", n=1)
    closed_trade(store, accs[manual["id"]], -400.0, charge=20.0, day="2026-12-02", n=2)
    store.save_options_fill(accs[opts["id"]], "2026-12-02", ofill("2026-12-02", 1500.0))

    one = a.get(f"/api/strategies/{manual['id']}/pnl").json()
    assert one["strategy"]["name"] == "ORB Manual" and one["today"] and "2026-12-25" in one["holidays"]
    assert [(r["date"], r["gross"], r["charges"], r["net"], r["trades"]) for r in one["rows"]] == [
        ("2026-12-01", 650.0, 40.0, 610.0, 1), ("2026-12-02", -400.0, 40.0, -440.0, 1)]
    both = a.get("/api/strategies/all/pnl").json()
    assert both["strategy"] == "all"
    assert [(r["date"], r["net"]) for r in both["rows"]] == [("2026-12-01", 610.0), ("2026-12-02", 1033.4)]

    tr = a.get("/api/strategies/all/pnl/trades?from=2026-12-01&to=2026-12-31").json()
    assert [d["date"] for d in tr["days"]] == ["2026-12-02", "2026-12-01"]  # newest first
    assert {t["strategy"] for t in tr["days"][0]["trades"]} == {"ORB Manual", "Iron Condor"}

    assert b.get(f"/api/strategies/{manual['id']}/pnl").status_code == 404
    assert b.get("/api/strategies/all/pnl").json()["rows"] == []
    assert a.get(f"/api/strategies/{manual['id']}/pnl/trades?from=2026-12-02&to=2026-12-01").status_code == 400
    assert a.get(f"/api/strategies/{manual['id']}/pnl/trades?from=2025-01-01&to=2026-12-01").status_code == 400
