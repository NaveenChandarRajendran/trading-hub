"""
recap.py - Trade Recap's maths (ADR 0020). Pure: no clock, no I/O, no locks. PAPER ONLY (nothing trades).

A paper account's P&L through the day, in ₹ after charges, quantities in units:
  net(t) = realized up to t + Σ open qty × (LTP(t) − average buy) − charges up to t
realized uses the paper engine's own rule (paper_engine.Position): a sale books (sell price − average buy) × qty.
The recorder (pnl_recorder.py) stores one net per account and minute (IST "HH:MM", 09:15-15:30); missing minutes stay
missing (gaps, never interpolated). The curve's peak and low (with their minutes), the final value, how much was given
back (peak − final, 0 when the peak is not above the final), won / lost from the day's closed round trips, and the
markers on the curve come from these functions.
"""
from collections import defaultdict

FIRST, LAST = "09:15", "15:30"


def session_minutes():
    """['09:15', '09:16', ..., '15:30']."""
    out, h, m = [], 9, 15
    while (h, m) <= (15, 30):
        out.append(f"{h:02d}:{m:02d}")
        h, m = (h + 1, 0) if m == 59 else (h, m + 1)
    return out


def r2(x):
    return round(float(x), 2) + 0.0


# ---------------------------------------------------------------- net from fills + prices
def net_at(fills, ltp):
    """fills: the day's fills up to t, oldest first ({security_id, side, qty, price, charges}); ltp: {security_id: LTP at
    t}. Returns {realized, unrealized, charges, net} as the paper engine computes them (average-cost realized)."""
    pos = defaultdict(lambda: {"qty": 0, "avg": 0.0})
    realized = charges = 0.0
    for f in fills:
        p = pos[f["security_id"]]
        charges += float(f.get("charges") or 0.0)
        if f["side"] == "BUY":
            p["avg"] = (p["avg"] * p["qty"] + f["price"] * f["qty"]) / (p["qty"] + f["qty"])
            p["qty"] += f["qty"]
        else:
            realized += (f["price"] - p["avg"]) * f["qty"]
            p["qty"] -= f["qty"]
            if p["qty"] <= 0:
                p["qty"], p["avg"] = 0, 0.0
    unrealized = sum((ltp[s] - p["avg"]) * p["qty"] for s, p in pos.items() if p["qty"] > 0 and ltp.get(s) is not None)
    return {"realized": r2(realized), "unrealized": r2(unrealized), "charges": r2(charges),
            "net": r2(realized + unrealized - charges)}


# ---------------------------------------------------------------- the curve
def points(rows):
    """Recorded rows ({minute "HH:MM", net}) -> [{t, net}] in session order, one per recorded minute (gaps stay gaps)."""
    by = {r["minute"]: r["net"] for r in rows if FIRST <= r["minute"] <= LAST}
    return [{"t": m, "net": r2(by[m])} for m in session_minutes() if m in by]


def summary(pts):
    """[{t, net}] -> {peak: {t, net}, low: {t, net}, final, gaveBack}; None values when there are no points. The first
    minute reaching the extreme is its time."""
    if not pts:
        return {"peak": None, "low": None, "final": None, "gaveBack": None}
    peak = max(pts, key=lambda p: (p["net"], -session_minutes().index(p["t"])))
    low = min(pts, key=lambda p: (p["net"], session_minutes().index(p["t"])))
    final = pts[-1]["net"]
    return {"peak": dict(peak), "low": dict(low), "final": final, "gaveBack": r2(max(0.0, peak["net"] - final))}


# ---------------------------------------------------------------- trades and markers from the fills
def trades(fills, name_of, reason_of=lambda order: ""):
    """The day's round trips per instrument (entry when flat -> back to flat), oldest first: {entry, exit, name, qty,
    avgIn, avgOut, gross, charges, net, open, reason}. fills: {time "HH:MM:SS", security_id, side, qty, price,
    charges, order}; name_of(security_id) -> contract label; reason_of(order) -> the exit reason if the order carries
    one, else ""."""
    out, cur = [], {}
    for f in fills:
        sid = f["security_id"]
        t = cur.get(sid)
        if t is None:
            if f["side"] != "BUY":
                continue  # a sale without a known entry (bought on an earlier day): not a trade of this day
            t = cur[sid] = {"entry": f["time"][:5], "exit": None, "name": name_of(sid), "qty": 0, "open": True,
                            "buyQty": 0, "buyValue": 0.0, "sellQty": 0, "sellValue": 0.0, "charges": 0.0, "reason": ""}
            out.append(t)
        t["charges"] += float(f.get("charges") or 0.0)
        if f["side"] == "BUY":
            t["buyQty"] += f["qty"]
            t["buyValue"] += f["qty"] * f["price"]
            t["qty"] += f["qty"]
        else:
            t["sellQty"] += f["qty"]
            t["sellValue"] += f["qty"] * f["price"]
            t["qty"] -= f["qty"]
            if t["qty"] <= 0:
                t["exit"], t["open"] = f["time"][:5], False
                t["reason"] = reason_of(f.get("order") or {})
                del cur[sid]
    rows = []
    for t in out:
        gross = t["sellValue"] - (t["sellQty"] / t["buyQty"]) * t["buyValue"] if t["buyQty"] else 0.0
        rows.append({"entry": t["entry"], "exit": t["exit"], "name": t["name"], "qty": t["buyQty"],
                     "avgIn": r2(t["buyValue"] / t["buyQty"]) if t["buyQty"] else None,
                     "avgOut": r2(t["sellValue"] / t["sellQty"]) if t["sellQty"] else None,
                     "gross": r2(gross), "charges": r2(t["charges"]), "net": r2(gross - t["charges"]),
                     "open": t["open"], "reason": t["reason"]})
    return rows


def won_lost(rows):
    closed = [t for t in rows if not t["open"]]
    return sum(1 for t in closed if t["net"] > 0), sum(1 for t in closed if t["net"] <= 0)


def markers(fills, name_of, lot_size_of=lambda sid: None, reason_of=lambda order: ""):
    """One marker per fill from how the position changed: BUY from flat = entry, BUY while long = add, SELL leaving
    quantity = partial, SELL to flat = exit. {t "HH:MM", kind, label}."""
    held, out = defaultdict(int), []
    for f in fills:
        sid, qty = f["security_id"], f["qty"]
        lot = lot_size_of(sid)
        size = f"{qty // lot}L" if lot else f"{qty} qty"
        if f["side"] == "BUY":
            kind = "add" if held[sid] > 0 else "entry"
            held[sid] += qty
        else:
            held[sid] = max(0, held[sid] - qty)
            kind = "partial" if held[sid] > 0 else "exit"
        why = reason_of(f.get("order") or {}) if kind in ("exit", "partial") else ""
        out.append({"t": f["time"][:5], "kind": kind,
                    "label": f"{kind.capitalize()} {f['side']} {size} {name_of(sid)} @ {f['price']:.2f}"
                             + (f" ({why})" if why else "")})
    return out


def order_reason(order):
    """An exit reason the stored paper order already carries, or "": the engine's square-off, a manual stop / target
    (OCO), or an algo's order tag ("ORB Quick breakout exit: target" -> "target", "Trending OI stop loss" -> "stop
    loss"). Read-only; an OI Breakout exit carries its entry tag, which is not a reason, so it shows nothing."""
    reason, setup = (order.get("reason") or ""), (order.get("setup") or "").strip()
    if reason.startswith("Auto square-off"):
        return "square-off"
    if order.get("oco_group") and order.get("order_type") == "SL-M":
        return "SL"
    if order.get("oco_group") and order.get("order_type") == "LIMIT":
        return "target"
    if "exit:" in setup:
        return setup.rsplit("exit:", 1)[1].strip()
    if setup.startswith("Trending OI ") and not setup.startswith(("Trending OI entry", "Trending OI add")):
        return setup[len("Trending OI "):]
    return ""
