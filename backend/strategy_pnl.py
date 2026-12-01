"""
strategy_pnl.py - the P&L diary of a strategy (or all of a user's strategies), like Dhan's Traders Diary: realised
P&L per day and the trades of each day. Pure functions over what is already recorded; PAPER ONLY (nothing trades).

Sources, by strategy kind:
  manual / algo   the paper engine's records of each capital period (pt_accounts): day realised from pt_positions
                  (store.day_summary), charges and brokerage from the fills (pt_trades), trades = closed round trips
  options         the options engine's fills (op_fills): realised booked by each fill, its charges; trades = fills that
                  booked P&L (closing / settling a leg)

Day row: {date, gross, charges, brokerage, net, trades, fills}   gross = realised before charges; net = gross - charges.
Open positions are not counted (Dhan's diary is realised only).
"""
from collections import defaultdict

from scalper_reports import round_trips


def _row(date):
    return {"date": date, "gross": 0.0, "charges": 0.0, "brokerage": 0.0, "net": 0.0, "trades": 0, "fills": 0}


def _done(rows):
    out = []
    for d in sorted(rows):
        r = rows[d]
        for k in ("gross", "charges", "brokerage"):
            r[k] = round(r[k], 2)
        r["net"] = round(r["gross"] - r["charges"], 2)
        out.append(r)
    return out


def paper_days(day_summary, fills):
    """One paper account: store.day_summary rows ({date, realized, ...}) + its fills ({date, charges{...}, ...})."""
    rows = {}
    for s in day_summary:
        rows.setdefault(s["date"], _row(s["date"]))["gross"] += s["realized"]
    by_day = defaultdict(list)
    for f in fills:
        by_day[f["date"]].append(f)
    for d, fs in by_day.items():
        r = rows.setdefault(d, _row(d))
        r["charges"] += sum(f["charges"].get("total", 0.0) for f in fs)
        r["brokerage"] += sum(f["charges"].get("brokerage", 0.0) for f in fs)
        r["fills"] += len(fs)
        r["trades"] += len(round_trips(fs)[0])
    return _done(rows)


def options_days(fills):
    """One options account: op_fills ({time ISO IST, realized, charges{...}, ...})."""
    rows = {}
    for f in fills:
        d = f["time"][:10]
        r = rows.setdefault(d, _row(d))
        r["gross"] += f.get("realized", 0.0)
        r["charges"] += f["charges"].get("total", 0.0)
        r["brokerage"] += f["charges"].get("brokerage", 0.0)
        r["fills"] += 1
        if abs(f.get("realized", 0.0)) > 1e-9:
            r["trades"] += 1
    return _done(rows)


def merge(*row_lists):
    """Day rows of several accounts / strategies added up per date."""
    rows = {}
    for rl in row_lists:
        for x in rl:
            r = rows.setdefault(x["date"], _row(x["date"]))
            for k in ("gross", "charges", "brokerage", "trades", "fills"):
                r[k] += x[k]
    return _done(rows)


def paper_trades(fills):
    """A paper account's trades per day: closed round trips (and still-open ones, marked)."""
    by_day = defaultdict(list)
    for f in fills:
        by_day[f["date"]].append(f)
    out = {}
    for d, fs in by_day.items():
        closed, still_open = round_trips(fs)
        out[d] = ([{**t, "kind": "trade", "open": False} for t in closed]
                  + [{**t, "kind": "trade", "open": True} for t in still_open])
    return out


def options_trades(fills):
    """An options account's fills per day, each with what it booked."""
    out = defaultdict(list)
    for f in fills:
        name = f"{f.get('symbol', '')} {f.get('strike', 0):,.0f} {f.get('optionType', '')} {f.get('expiry', '')}".strip()
        out[f["time"][:10]].append({
            "kind": "fill", "name": name, "side": f["side"], "qty": f["qty"], "price": f["price"], "time": f["time"],
            "fillKind": f.get("kind", ""), "pnl": round(f.get("realized", 0.0), 2),
            "charges": round(f["charges"].get("total", 0.0), 2), "net": round(f.get("realized", 0.0) - f["charges"].get("total", 0.0), 2)})
    return dict(out)
