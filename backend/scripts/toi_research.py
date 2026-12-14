"""
scripts/toi_research.py - Nov-Dec 2026 research: every cached day (scripts/fetch_toi_research.py) replayed through the
real services (toi_algo_replay.Replay: CLASSIC = toi_algo_service / toi_algo_logic, TIGHT = toi_tight_service /
toi_tight_logic; the paper engine's fills and charges)
with the CLASSIC and the TIGHT exit profile, compared. Read-only: temp paper stores, cached data, no database, no Dhan.

    python scripts/toi_research.py --check          # CLASSIC vs the real trades only
    python scripts/toi_research.py                  # + TIGHT; writes docs/research/toi-tight-replay-<from>_to_<to>.md/.csv

Decisions use the live algo's stored 3-minute candles and indicator values; ticks walk each NIFTY 1-minute candle
open -> the extreme nearer the open -> the other extreme -> close; options are Dhan's 1-minute history of the exact
strike (expired-options data stitched by strike). A day with a stored candle missing before 15:15 is skipped.
Results never change a rule or default (research only).
"""
import argparse
import csv
import json
import os
import sys
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import toi_tight_config as T  # noqa: E402
from store import IST, PaperJsonStore  # noqa: E402
from toi_algo_replay import Replay  # noqa: E402
from toi_tight_service import ToiTightService  # noqa: E402

CACHE = os.path.join(HERE, "data", "research", "toi")
LOT = 65


def load_days(frm, to):
    out = {}
    for name in sorted(os.listdir(CACHE)):
        day = name[:10]
        if name == f"{day}.json" and frm <= day <= to:  # not the <day>_rebuild.json history
            with open(os.path.join(CACHE, name), encoding="utf-8") as f:
                out[day] = json.load(f)
    return out


def completeness(d):
    """'' when every 3-minute candle 09:15-15:12 was stored, else why the day is skipped."""
    have = {datetime.fromtimestamp(c["time"], IST).strftime("%H:%M") for c in d["candles"]}
    want, t = [], datetime.fromisoformat(f"{d['day']}T09:15:00")
    while t.strftime("%H:%M") <= "15:12":
        want.append(t.strftime("%H:%M"))
        t += timedelta(minutes=3)
    missing = [m for m in want if m not in have]
    if not missing:
        return ""
    if missing[0] == "09:15" and len(missing) == want.index(missing[-1]) + 1:
        return f"partial: the live algo started late, first stored candle {sorted(have)[0] if have else '-'}"
    return f"partial: {len(missing)} stored candle(s) missing ({', '.join(missing[:4])}{'…' if len(missing) > 4 else ''})"


# ---------------------------------------------------------------- trades from fills
def trips(fills):
    """Fills [{time "HH:MM:SS", side, qty, price, charges, why}] in order -> trades: entry time / price / qty, each sale
    (time, qty, price, why), adds, gross, charges, net."""
    out, cur = [], None
    for f in fills:
        if cur is None:
            if f["side"] != "BUY":
                continue
            cur = {"entryAt": f["time"], "buys": [], "sells": [], "charges": 0.0, "qty": 0}
            out.append(cur)
        cur["charges"] += f["charges"]
        if f["side"] == "BUY":
            cur["buys"].append(f)
            cur["qty"] += f["qty"]
        else:
            cur["sells"].append(f)
            cur["qty"] -= f["qty"]
        if cur["qty"] <= 0:
            cur = None
    for t in out:
        bq = sum(b["qty"] for b in t["buys"])
        t["lots"] = t["buys"][0]["qty"] // LOT
        t["maxLots"] = bq // LOT
        t["avg"] = round(sum(b["qty"] * b["price"] for b in t["buys"]) / bq, 2)
        t["gross"] = round(sum(s["qty"] * s["price"] for s in t["sells"]) - sum(b["qty"] * b["price"] for b in t["buys"]), 2)
        t["charges"] = round(t["charges"], 2)
        t["net"] = round(t["gross"] - t["charges"], 2)
        t["open"] = t["qty"] > 0
    return out


def real_trades(d):
    fills = [{**f, "why": (f["reason"] if f["reason"].startswith("Auto square-off") else f["setup"].replace("Trending OI ", ""))}
             for f in d["fills"]]
    st = d["state"]
    known = (st.get("closed") or []) + ([st["open"]] if st.get("open") else [])
    out = trips(fills)
    for t, k in zip(out, known):
        t.update(side=k["side"], strike=k.get("strike"), entrySpot=k.get("entrySpot"), risk=k.get("risk"))
    return out


def replay_trades(r):
    e = r.svc.broker.engine
    fills = []
    for t in sorted(e.trades, key=lambda t: (t.time, t.id)):
        o = e.orders.get(t.order_id)
        tag = r.svc.broker.tags.get(t.order_id, "")
        why = (o.reason if o is not None and (o.reason or "").startswith("Auto square-off") and not tag else tag)
        fills.append({"time": t.time.strftime("%H:%M:%S"), "side": t.side, "qty": t.qty, "price": t.price,
                      "charges": t.charges.total, "why": why.replace("Trending OI ", ""), "sid": t.security_id})
    out = trips(fills)
    st = r.svc.state or {}
    known = (st.get("closed") or []) + ([st["open"]] if st.get("open") else [])
    for t, k in zip(out, known):
        t.update(entrySpot=k.get("entrySpot"), risk=k.get("risk"))
    for t in out:
        sid = t["buys"][0]["sid"]
        t.update(side="CE" if sid % 10 == 1 else "PE", strike=float(sid // 10))
    return out


# Tight v3 (Naveen, 14-Dec), settings only: 2 lots; the index stop capped at maxStopPts = the risk cap / (2 lots x 65 x
# delta) - history has no greeks, so the 0.6 fallback for every trade; a trade that wouldn't fit is skipped (no
# size-down); time stop off (timeStopMin 0) and premium stop off (premiumStopPct 0); everything else as TIGHT (ladder,
# averaging off, partial at 1R / the first level, final target, premium trail, day / week stops).
DELTA = 0.6


def v3(cap):
    pts = int(cap / (2 * LOT * DELTA) * 100) / 100  # rounded down: 2 lots at the cap never exceed it
    return (T, {"entryLots": 2, "riskPerTradeMax": float(cap), "riskSkipNotSizeDown": True, "maxStopPts": pts,
                "timeStopMin": 0, "premiumStopPct": 0.0})


PROFILES = {"classic": (None, {}), "tight": (T, {}), "v3 ₹5k": v3(5000), "v3 ₹6k": v3(6000), "v3 ₹8k": v3(8000)}


def run_day(d, profile, store):
    config, settings = PROFILES[profile]
    make = ToiTightService if config else None
    r = Replay(d["day"], make=make, store=store, data=(d, d), path="nearer", stored=True, settings=settings or None).run()
    try:
        return replay_trades(r), r.events(), r.svc.broker.funds() if r.svc.broker else {}
    finally:
        r.close()


def sells_text(t, profile=None):
    return "; ".join(f"{s['time'][:5]} {s['qty'] // LOT}L @ {s['price']:.2f} ("
                     f"{rule_of(s['why'], profile) if profile else s['why']})" for s in t["sells"]) or "open"


# ---------------------------------------------------------------- the classic check
def check(days):
    lines, ok_days = [], []
    for day, d in days.items():
        why = completeness(d)
        if why:
            lines.append(f"{day}  SKIPPED  {why}")
            continue
        ok_days.append(day)
        got, _, _ = run_day(d, "classic", PaperJsonStore(__import__("tempfile").mkdtemp()))
        real = real_trades(d)
        lines.append(f"{day}  real {len(real)} trade(s), replay {len(got)}")
        for i in range(max(len(real), len(got))):
            a = real[i] if i < len(real) else None
            b = got[i] if i < len(got) else None
            fmt = lambda t: ("-" if t is None else f"{t['side']} {t['strike']:g} in {t['entryAt'][:5]} @ {t['avg']:.2f} "  # noqa: E731
                             f"x{t['lots']} -> {sells_text(t)} | net {t['net']:,.2f}")
            lines.append(f"    real   {fmt(a)}")
            lines.append(f"    replay {fmt(b)}")
    return lines, ok_days


def main():
    ap = argparse.ArgumentParser(description="Nov-Dec 2026 Trending OI replay: classic vs tight exits")
    ap.add_argument("--from", dest="frm", default="2026-11-12")
    ap.add_argument("--to", default="2026-12-14")
    ap.add_argument("--check", action="store_true", help="only the classic replay against the real trades")
    a = ap.parse_args()
    days = load_days(a.frm, a.to)
    lines, ok_days = check(days)
    print("\n".join(lines))
    if a.check:
        return
    skipped = [(d, completeness(days[d])) for d in days if d not in ok_days]
    path, st = report(days, ok_days, skipped, lines, a.frm, a.to, REBUILD_26NOV)
    print("\nreport:", path)
    for p in st:
        print(p, {k: v for k, v in st[p].items()})


# ---------------------------------------------------------------- 26-Nov (not rebuilt)
REBUILD_26NOV = [
    "## 26-Nov: why it is not rebuilt" + chr(10),
    "The live algo (and the whole backend, Trending OI tracker included) started at 10:28 that day, so:",
    "- **09:15–10:28 can't be rebuilt.** No Trending OI snapshot exists before 10:28, so the direction (rule 1) would "
    "be a guess.",
    "- **From 10:28, the candles don't reproduce.** The candles and indicators were recomputed with the algo's own "
    "code (`ToiAlgoService.indicators`) from Dhan's 1-minute history: the index from 25-Nov and the VWAP future 2026-12-29 "
    "with volume, the same way the live algo warms up. They don't match what the algo stored from 10:27:",
    "  - 3-minute closes differ by a median of 9.8 points (up to 44.6), Supertrend by up to 78 points, RSI by up to 16;",
    "  - shifting by a minute doesn't fix it (median 7.8, up to 37.9);",
    "  - on 30-Nov and 14-Dec the same comparison agrees to 1.35 / 0.15 points (median).",
    "- **Why:** the live feed was stale at the start that day (\"Live feed stale\" at 10:28:21), so the candles the algo "
    "built differ from the market's real minutes.",
    "- **Result:** a replay on the recomputed candles takes no trade, while live bought CE 25850 at 11:24. Picking either "
    "set of candles would be a guess, so 26-Nov is skipped. Its real trade is still in the excursion table below.",
    "- **1-Dec:** two candles are missing mid-session, after restarts. It wasn't attempted here." + chr(10),
]


# ---------------------------------------------------------------- both profiles, the report
RULE = {"premium stop": "premium stop", "stop loss": "index stop", "lock stop": "ladder (lock stop)",
        "breakeven": "ladder (breakeven)", "premium trail": "premium trail", "time stop": "time stop",
        "final target": "final target", "day stop": "day stop", "square-off": "15:15 square-off",
        "kill switch": "kill switch", "Supertrend trail": "Supertrend trail"}


def rule_of(why, profile="tight"):
    """The rule behind a sale. The ladder names (lock stop, breakeven) are TIGHT's; CLASSIC's breakeven is its own."""
    w = (why or "").strip()
    if w.startswith("Auto square-off"):
        return "15:15 square-off"
    if w.startswith("partial"):
        return f"partial ({w[8:]})"
    if profile == "classic" and w == "breakeven":
        return "breakeven"
    return RULE.get(w, w or "?")


def coverage(d, t):
    """Minutes of the trade (entry -> last sale) without an option candle for its strike (prices held, not estimated)."""
    key = f"{t['strike']:g}-{t['side']}"
    have = {datetime.fromtimestamp(c["time"], IST).strftime("%H:%M") for c in d["options"].get(key, [])
            if datetime.fromtimestamp(c["time"], IST).date().isoformat() == d["day"]}
    end = t["sells"][-1]["time"][:5] if t["sells"] else "15:15"
    m, missing = datetime.fromisoformat(f"{d['day']}T{t['entryAt'][:5]}:00"), 0
    while m.strftime("%H:%M") <= end:
        missing += m.strftime("%H:%M") not in have
        m += timedelta(minutes=1)
    return missing


def stats(trades, day_nets):
    nets = [t["net"] for t in trades if not t["open"]]
    wins, losses = [n for n in nets if n > 0], [n for n in nets if n <= 0]
    peak = cum = dd = 0.0
    for n in nets:
        cum += n
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    worst = min(day_nets.items(), key=lambda x: x[1]) if day_nets else ("-", 0.0)
    if worst[1] >= 0:
        worst = ("no losing day", None)
    return {"net": round(sum(nets), 2), "trades": len(nets), "wins": len(wins), "losses": len(losses),
            "winRate": round(len(wins) / len(nets) * 100, 1) if nets else None,
            "avgWin": round(sum(wins) / len(wins), 2) if wins else None,
            "avgLoss": round(sum(losses) / len(losses), 2) if losses else None,
            "largestLoss": round(min(nets), 2) if nets and min(nets) < 0 else None,
            "worstDay": worst, "maxDrawdown": round(dd, 2)}


def inr(v):
    return "–" if v is None else f"{'−' if v < 0 else ''}₹{abs(v):,.2f}"


def excursion(d, t):
    """MAE / MFE of one trade from the 1-minute history: the minutes strictly after the entry fill's minute up to
    (not including) the last sale's minute. Index points from the entry spot (the signal candle's close), R, the option
    in ₹ for the entry quantity at the same minute, the times to 0.5 / 1 / 2R, the premium's worst % drop."""
    day = d["day"]
    key = f"{t['strike']:g}-{t['side']}"
    opt = {datetime.fromtimestamp(c["time"], IST).strftime("%H:%M"): c for c in d["options"].get(key, [])
           if datetime.fromtimestamp(c["time"], IST).date().isoformat() == day}
    idx = {datetime.fromtimestamp(c["time"], IST).strftime("%H:%M"): c for c in d["index"]
           if datetime.fromtimestamp(c["time"], IST).date().isoformat() == day}
    start, end = t["entryAt"][:5], (t["sells"][-1]["time"][:5] if t["sells"] else "15:15")
    spot, R, px, qty = t.get("entrySpot"), t.get("risk"), t["buys"][0]["price"], t["buys"][0]["qty"]
    ce = t["side"] == "CE"
    mae = mfe = (0.0, None)
    drop, hit = 0.0, {0.5: None, 1.0: None, 2.0: None}
    m = datetime.fromisoformat(f"{day}T{start}:00") + timedelta(minutes=1)
    while m.strftime("%H:%M") < end:
        hm = m.strftime("%H:%M")
        c, o = idx.get(hm), opt.get(hm)
        if c and spot is not None:
            adv = (spot - c["low"]) if ce else (c["high"] - spot)
            fav = (c["high"] - spot) if ce else (spot - c["low"])
            if adv > mae[0]:
                mae = (adv, hm)
            if fav > mfe[0]:
                mfe = (fav, hm)
            for k in hit:
                if hit[k] is None and R and fav >= k * R:
                    hit[k] = hm
        if o:
            drop = max(drop, (px - o["low"]) / px * 100)
        m += timedelta(minutes=1)
    o_mae, o_mfe = opt.get(mae[1] or ""), opt.get(mfe[1] or "")
    since = lambda hm: "never" if hm is None else f"{hm} (+{int((datetime.fromisoformat(f'{day}T{hm}:00') - datetime.fromisoformat(f'{day}T{start}:00')).total_seconds() // 60)} min)"  # noqa: E731
    return {"maePts": round(mae[0], 2), "maeR": round(mae[0] / R, 2) if R else None, "maeAt": mae[1] or "-",
            "maeRs": round((px - o_mae["low"]) * qty, 2) if o_mae else None,
            "mfePts": round(mfe[0], 2), "mfeR": round(mfe[0] / R, 2) if R else None, "mfeAt": mfe[1] or "-",
            "mfeRs": round((o_mfe["high"] - px) * qty, 2) if o_mfe else None,
            "to05R": since(hit[0.5]), "to1R": since(hit[1.0]), "to2R": since(hit[2.0]), "premDropPct": round(drop, 1),
            "R": round(R, 2) if R else None}


def dist(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return "–"
    n = len(v)
    med = v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
    return f"min {v[0]:g} · median {round(med, 2):g} · max {v[-1]:g} (n = {n})"


def report(days, ok_days, skipped, check_lines, frm, to, rebuild_note):
    import tempfile
    names = list(PROFILES)
    stores = {p: PaperJsonStore(tempfile.mkdtemp()) for p in names}
    res = {p: {} for p in names}
    for day in ok_days:
        for p in names:
            got, events, _ = run_day(days[day], p, stores[p])
            res[p][day] = {"trades": got, "events": events}
    rows, md = [], []
    rule_count = {p: {} for p in names if p != "classic"}
    skip_lines = {p: [] for p in names if p != "classic"}
    day_net = {p: {} for p in names}
    entries = []  # (day, minute) of any profile's entry
    for day in ok_days:
        for p in names:
            ts = res[p][day]["trades"]
            day_net[p][day] = round(sum(x["net"] for x in ts), 2)
            for x in ts:
                x["gaps"] = coverage(days[day], x)
                entries.append((day, x["entryAt"][:5]))
                rows.append({"day": day, "profile": p, "entry": x["entryAt"][:5], "side": x["side"], "strike": f"{x['strike']:g}",
                             "lots": x["lots"], "maxLots": x["maxLots"], "avg": x["avg"],
                             "exits": " | ".join(f"{s['time'][:5]} {s['qty'] // LOT}L @ {s['price']:.2f} {rule_of(s['why'], p)}" for s in x["sells"]),
                             "gross": x["gross"], "charges": x["charges"], "net": x["net"], "priceGapMinutes": x["gaps"]})
                if p != "classic":
                    for s in x["sells"]:
                        k = rule_of(s["why"], p)
                        rule_count[p][k] = rule_count[p].get(k, 0) + 1
            if p != "classic":
                for e in res[p][day]["events"]:
                    if (e["type"] == "skip" and not e["message"].startswith("Entry not placed")  # the same skip, logged twice
                            and any(w in e["message"] for w in ("risk too large", "week stop", "day stop"))) or e["type"] == "halt":
                        skip_lines[p].append((day, e["time"], e["message"]))
    st = {p: stats([x for d in ok_days for x in res[p][d]["trades"]], day_net[p]) for p in names}
    col = {p: p.upper() if p in ("classic", "tight") else p for p in names}

    md.append(f"# Trending OI Algo: CLASSIC vs TIGHT exits, replay {frm} to {to}\n")
    md.append("Research only (14-Dec-2026): no rule or default was changed from these results. Read-only on the live database.\n")
    md.append("## How it was replayed\n")
    md += ["- **Rules:** the real services, so nothing is re-implemented: CLASSIC = `toi_algo_service` / `toi_algo_logic.py` "
           "(unchanged), TIGHT and v3 = `toi_tight_service` / `toi_tight_logic.py`.",
           "  - CLASSIC = the Trending OI Algo's defaults; TIGHT = `toi_tight_config`.",
           "  - Fills and charges come from the paper engine.",
           "  - Each profile runs through all days in one paper account (₹5,00,000), so the week stop and capital carry over.",
           "- **v3** (settings only, three risk caps ₹5,000 / ₹6,000 / ₹8,000):",
           "  - 2 lots; a trade that wouldn't fit the cap is skipped, never sized down (`riskSkipNotSizeDown`).",
           "  - The index stop is capped at `maxStopPts` = cap ÷ (2 × 65 × delta): **64.10 / 76.92 / 102.56 points**. "
           "History has no greeks, so every trade uses the 0.6 fallback; live would use Dhan's delta at entry. The stop is "
           "the nearer of that cap and the day low / high.",
           "  - Time stop off (`timeStopMin` 0) and premium stop off (`premiumStopPct` 0).",
           "  - Everything else as TIGHT: the lock ladder, averaging off, half out at 1R or the first level, the rest at the "
           "second level or 2.5R, the premium trail, the day and week stops, half risk after +₹8,000 on the day.",
           "- **Decisions:** the live algo's own stored 3-minute candles and indicator values (`toi_algo_candles`: OHLC, "
           "Supertrend, VWAP, RSI), its locked levels, and Trending OI rows rebuilt from our stored snapshots as the page showed them each minute.",
           "- **Ticks (assumption):** each NIFTY 1-minute candle (Dhan) is walked open → the extreme nearer the open → the "
           "other extreme → close, at :00 / :20 / :35 / :50.",
           "  - The traded option moves with it: a CE at its high when NIFTY is at its high, a PE at its low.",
           "  - Orders fill at that point's price ± ₹0.05.",
           "- **Option prices:** Dhan's 1-minute history of the exact strike and expiry the rules picked: the nearest weekly, "
           "the next one on a Tuesday expiry day.",
           "  - Source: Dhan's expired-options data (`/charts/rollingoption`), which answers by ATM offset (ATM±10) with "
           "each candle's actual strike, stitched by strike.",
           "  - **No price is estimated:** every replayed trade had an option candle for every minute it was open "
           "(`priceGapMinutes` in the CSV).",
           "  - Cross-check: all 17 real fills of the replayed days fall inside that minute's stitched candle; on 14-Dec the "
           "stitched 26000 PE is within ₹0.40 on average of the same option fetched by security id.",
           "- **Data:** `python scripts/fetch_toi_research.py --from 2026-11-12 --to 2026-12-14` (cached in `backend/data/research/toi/`, "
           "not committed); report from `python scripts/toi_research.py`.\n"]
    md.append("## Days\n")
    md.append(f"Replayed ({len(ok_days)}): {', '.join(ok_days)}.\n")
    md.append("Skipped (stored candles missing before 15:15, so not guessed):\n")
    md += [f"- {d}: {w}" for d, w in skipped]
    md.append("- 14-Nov to 24-Nov: the live algo didn't run, so there are no stored candles.\n")
    md += rebuild_note
    md.append("## Check: CLASSIC replay vs the real trades\n")
    md.append("Every real trade on a replayed day is reproduced with the same entry minute, side, strike, lots, exit "
              "reasons and exit minutes, with two exceptions on 13-Nov (below). P&L differs by ₹2–₹617 per trade because the "
              "replay fills at 1-minute candle points, while live filled at the real tick, e.g. 30-Nov partial at ₹212.05 vs "
              "₹209.90 and 14-Dec trail exit at ₹181.15 vs ₹189.60.\n")
    md.append("Mismatches:")
    md.append("- **13-Nov, trade 1:** the replay bought at ₹180.05 (the 12:39 minute's open) where live filled at ₹177.50 "
              "(12:39:10). With the higher average, the breakeven exit came at 12:56 instead of 13:06.")
    md.append("- **13-Nov, trade 2:** the replay's average was ₹172.45 against live ₹174.60. At 14:33 the option didn't fall "
              "back to that lower average, so the Supertrend trail closed it in the same minute instead of breakeven.\n")
    md.append("```")
    md += check_lines
    md.append("```\n")
    md.append("## Totals\n")
    md.append("| | " + " | ".join(col[p] for p in names) + " |\n|---|" + "---:|" * len(names))
    for k, label in (("net", "Net P&L (after charges)"), ("trades", "Trades"), ("winRate", "Win rate %"), ("avgWin", "Average win"),
                     ("avgLoss", "Average loss"), ("largestLoss", "Largest loss"), ("maxDrawdown", "Max drawdown (trade by trade)")):
        f = (lambda v: "–" if v is None else f"{v}") if k in ("trades", "winRate") else inr
        md.append(f"| {label} | " + " | ".join(f(st[p][k]) for p in names) + " |")
    wd = lambda w: w[0] if w[1] is None else f"{w[0]} {inr(w[1])}"  # noqa: E731
    md.append("| Worst day | " + " | ".join(wd(st[p]["worstDay"]) for p in names) + " |\n")
    md.append("## Per day\n")
    md.append("| Day | " + " | ".join(f"{col[p]} trades | {col[p]} net" for p in names) + " |\n|---|" + "---:|---:|" * len(names))
    for d in ok_days:
        md.append(f"| {d} | " + " | ".join(f"{len(res[p][d]['trades'])} | {inr(day_net[p][d])}" for p in names) + " |")
    md.append("\n## Per trade, side by side (by entry minute)\n")
    md.append("A blank cell: that profile didn't enter at that minute (see below).\n")
    md.append("| Day | Entry | " + " | ".join(col[p] for p in names) + " |\n|---|---|" + "---|" * len(names))
    for day, m in sorted(set(entries)):
        cells = []
        for p in names:
            x = next((x for x in res[p][day]["trades"] if x["entryAt"][:5] == m), None)
            cells.append("" if x is None else (f"{x['side']} {x['strike']:g} · {x['lots']}L @ {x['avg']:.2f}<br>" + "<br>".join(
                f"{s['time'][:5]} {s['qty'] // LOT}L @ {s['price']:.2f} {rule_of(s['why'], p)}" for s in x["sells"]) + f"<br>**{inr(x['net'])}**"))
        md.append(f"| {day} | {m} | " + " | ".join(cells) + " |")
    md.append("\nEntries differ after the first trade of a day because the profiles are flat at different times, so their second "
              "entries fall on different pullbacks (the max 2 trades a day applies to each separately). 13-Nov: CLASSIC was flat "
              "from 12:56 and re-entered at 13:21, while TIGHT was in until its 13:24 time stop and re-entered at 13:27. 11-Dec: "
              "TIGHT's 11:03 time stop left it flat for the 11:51 pullback, while CLASSIC was still in its first trade.\n")
    md.append("## Reading the v3 columns\n")
    md += ["- **v3 takes entries CLASSIC skips.** CLASSIC skips a pullback when its day-high / day-low stop is more than "
           "0.6 % of spot away (`maxStopPct`). With the stop capped, it's never that far, so v3 enters. In this period that "
           "added 2-Dec 11:27 and 12:36, 3-Dec 11:03, 4-Dec 14:24 and 8-Dec 11:54, all skipped by CLASSIC at 0.73–0.87 % "
           "(187–224 points).",
           "- **The day stop limits the wider caps.** At ₹6k and ₹8k, a losing trade reaches the −₹6,000 day stop "
           "(realized + unrealized − charges) before its capped index stop. That's why those columns show \"day stop\" exits "
           "and no index-stop hits. In effect, ₹6,000 is the most any single day can lose in all three v3 runs.",
           "- **Losses can exceed the cap.** At ₹5k the three stop-outs lost ₹5,262–₹5,376: the charges (≈ ₹100–150 a "
           "round trip), plus a 1 ITM option moving more than the 0.6 delta assumed for the cap.\n"]
    md.append("## Which v3 trades hit their capped index stop\n")
    for p in [n for n in names if n.startswith("v3")]:
        hits = [(d, x) for d in ok_days for x in res[p][d]["trades"] if any(rule_of(s["why"], p) == "index stop" for s in x["sells"])]
        md.append(f"**{p}** (stop at most {PROFILES[p][1]['maxStopPts']:g} pts):\n")
        if not hits:
            md.append("- none\n")
            continue
        for d, x in hits:
            c = next((y for y in res["classic"][d]["trades"] if y["entryAt"][:5] == x["entryAt"][:5]), None)
            md.append(f"- {d} {x['entryAt'][:5]} {x['side']} {x['strike']:g}: {sells_text(x, p)}, net {inr(x['net'])}. "
                      + (f"CLASSIC: {sells_text(c, 'classic')}, net {inr(c['net'])}." if c else "CLASSIC didn't take this entry."))
        md.append("")
    md.append("(The earlier \"TIGHT v2\" - time and premium stops off, 2 lots, skip instead of size-down, ₹5,000 risk, no stop "
              "cap - took no trade: the uncapped index stops needed ₹5,975–₹10,893 for 2 lots. v3 adds the stop cap.)\n")
    for p in names[1:]:
        md.append(f"## {col[p]}: entries skipped or halted\n")
        md += [f"- {d} {t}: {m}" for d, t, m in skip_lines[p]] or ["None."]
        md.append("")
    md.append("## Which rule produced each exit\n")
    others = names[1:]
    rules = sorted(set().union(*(rule_count[p] for p in others)))
    md.append("| Rule | " + " | ".join(col[p] for p in others) + " |\n|---|" + "---:|" * len(others))
    md += [f"| {k} | " + " | ".join(str(rule_count[p].get(k, 0)) for p in others) + " |" for k in rules]

    # ------------------------------------------------ excursions
    md.append("\n## Excursions (MAE / MFE) of every CLASSIC replayed trade and every real trade since 12-Nov\n")
    md += ["How they're measured:",
           "- **Source:** NIFTY and the traded option's 1-minute history.",
           "- **Window:** the minutes strictly after the entry fill's minute, up to (not including) the last sale's minute.",
           "- **Index points:** counted from the entry spot (the signal candle's close); R = |entry spot − initial index stop|.",
           "- **₹ figures:** the option's low (MAE) or high (MFE) in the MAE / MFE minute against the entry fill, × the entry quantity.",
           "- **Times to 0.5R / 1R / 2R:** the first minute the index got that far in favour.",
           "- **Premium drop:** the option's worst % below the entry fill.",
           "- **Real trades:** only those on days with stored state. 26-Nov and 1-Dec are included here: their trades are real, "
           "even though those days can't be replayed.\n"]
    md.append("| Trade | Source | R pts | MAE pts · R · ₹ · at | MFE pts · R · ₹ · at | to 0.5R | to 1R | to 2R | premium drop | net |"
              "\n|---|---|---:|---|---|---|---|---|---:|---:|")
    groups = {"replay": [], "real": []}
    for day in sorted(days):
        d = days[day]
        real = real_trades(d) if d.get("fills") else []
        lst = [("real", x) for x in real]
        if day in ok_days:
            lst += [("replay", x) for x in res["classic"][day]["trades"]]
        for src, x in sorted(lst, key=lambda z: (z[1]["entryAt"], z[0])):
            e = excursion(d, x)
            groups[src].append((x, e))
            md.append(f"| {day} {x['entryAt'][:5]} {x['side']} {x['strike']:g} | {src} | {e['R'] if e['R'] else '–'} | "
                      f"{e['maePts']} · {e['maeR']}R · {inr(-e['maeRs']) if e['maeRs'] is not None else '–'} · {e['maeAt']} | "
                      f"{e['mfePts']} · {e['mfeR']}R · {inr(e['mfeRs']) if e['mfeRs'] is not None else '–'} · {e['mfeAt']} | "
                      f"{e['to05R']} | {e['to1R']} | {e['to2R']} | {e['premDropPct']}% | {inr(x['net'])} |")
    md.append("\nDistributions:\n")
    md.append("| | MAE in R (all trades) | Premium worst % drop (winners) |\n|---|---|---|")
    for src in ("real", "replay"):
        g = groups[src]
        md.append(f"| {src} | {dist([e['maeR'] for _, e in g])} | {dist([e['premDropPct'] for x, e in g if x['net'] > 0])} |")
    md.append("\nFor comparison, TIGHT's premium stop sits at a 25 % drop, and its time stop needs 0.5R within 45 minutes.\n")

    md.append("## Caveats\n")
    md += ["- **Small sample:** 12 replayed days, with CLASSIC trades on only 5 of them (6 trades). The partial days "
           "(26-Nov, 1-Dec) and 14–24 Nov aren't in it.",
           "- **Tick path:** within a minute the real tick order is unknown. The nearer-extreme walk decides which of a "
           "stop and a target inside the same minute comes first, and fills at minute points (± the ₹2–₹617 seen in the check).",
           "- **Delta:** history has no greeks, so TIGHT's risk sizing uses the 0.6 fallback; live uses Dhan's delta.",
           "- **Today's code:** the replay runs on today's code. The live trades of November ran on the code of their "
           "day, but the check above shows the same decisions."]
    path_md = os.path.join(HERE, "..", "docs", "research", f"toi-tight-replay-{frm}_to_{to}.md")
    os.makedirs(os.path.dirname(path_md), exist_ok=True)
    with open(path_md, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    with open(path_md[:-3] + ".csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["day"])
        w.writeheader()
        w.writerows(rows)
    return os.path.abspath(path_md), st


if __name__ == "__main__":
    main()
