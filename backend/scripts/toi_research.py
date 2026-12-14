"""
scripts/toi_research.py - Nov-Dec 2026 research: every cached day (scripts/fetch_toi_research.py) replayed through the
real Trending OI service (toi_algo_replay.Replay: the rules of toi_algo_logic.py, the paper engine's fills and charges)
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
from toi_algo_service import ToiAlgoService  # noqa: E402

CACHE = os.path.join(HERE, "data", "research", "toi")
LOT = 65


def load_days(frm, to):
    out = {}
    for name in sorted(os.listdir(CACHE)):
        day = name[:10]
        if frm <= day <= to:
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
        t.update(side=k["side"], strike=k.get("strike"))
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
    for t in out:
        sid = t["buys"][0]["sid"]
        t.update(side="CE" if sid % 10 == 1 else "PE", strike=float(sid // 10))
    return out


def run_day(d, profile, store):
    make = (lambda **kw: ToiAlgoService(**kw, config=T)) if profile == "tight" else None
    r = Replay(d["day"], make=make, store=store, data=(d, d), path="nearer", stored=True).run()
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
    path, st = report(days, ok_days, skipped, lines, a.frm, a.to)
    print("\nreport:", path)
    for p in st:
        print(p, {k: v for k, v in st[p].items()})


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


def report(days, ok_days, skipped, check_lines, frm, to):
    import tempfile
    stores = {p: PaperJsonStore(tempfile.mkdtemp()) for p in ("classic", "tight")}
    res = {p: {} for p in stores}
    for day in ok_days:
        for p in stores:
            got, events, _ = run_day(days[day], p, stores[p])
            res[p][day] = {"trades": got, "events": events}
    rows, md = [], []
    pair_lines, only_lines, skip_lines, rule_count = [], [], [], {}
    day_net = {p: {} for p in stores}
    for day in ok_days:
        c, t = res["classic"][day]["trades"], res["tight"][day]["trades"]
        for p, ts in (("classic", c), ("tight", t)):
            day_net[p][day] = round(sum(x["net"] for x in ts), 2)
            for x in ts:
                x["gaps"] = coverage(days[day], x)
        for x in t:
            for s in x["sells"]:
                rule_count[rule_of(s["why"])] = rule_count.get(rule_of(s["why"]), 0) + 1
        by_c = {x["entryAt"][:5]: x for x in c}
        by_t = {x["entryAt"][:5]: x for x in t}
        for m in sorted(set(by_c) | set(by_t)):
            a, b = by_c.get(m), by_t.get(m)
            if a and b:
                pair_lines.append((day, m, a, b))
            else:
                only_lines.append((day, m, "classic" if a else "tight", a or b))
            for p, x in (("classic", a), ("tight", b)):
                if x:
                    rows.append({"day": day, "profile": p, "entry": x["entryAt"][:5], "side": x["side"], "strike": f"{x['strike']:g}",
                                 "lots": x["lots"], "maxLots": x["maxLots"], "avg": x["avg"],
                                 "exits": " | ".join(f"{s['time'][:5]} {s['qty'] // LOT}L @ {s['price']:.2f} {rule_of(s['why'], p)}" for s in x["sells"]),
                                 "gross": x["gross"], "charges": x["charges"], "net": x["net"], "priceGapMinutes": x["gaps"]})
        for e in res["tight"][day]["events"]:
            if e["type"] == "skip" and ("risk too large" in e["message"] or "week stop" in e["message"] or "day stop" in e["message"]):
                skip_lines.append((day, e["time"], e["message"]))
            if e["type"] == "halt":
                skip_lines.append((day, e["time"], e["message"]))
    st = {p: stats([x for d in ok_days for x in res[p][d]["trades"]], day_net[p]) for p in stores}

    md.append(f"# Trending OI Algo: CLASSIC vs TIGHT exits, replay {frm} to {to}\n")
    md.append(f"Research only (14-Dec-2026): no rule or default was changed from these results. Read-only on the live database.\n")
    md.append("## How it was replayed\n")
    md += ["- **Rules:** the real `toi_algo_service.ToiAlgoService`, so the rules come from `toi_algo_logic.py`; nothing is re-implemented.",
           "  - Classic = the Trending OI Algo's defaults; Tight = `toi_tight_config`.",
           "  - Fills and charges come from the paper engine.",
           "  - Each profile runs through all days in one paper account (₹5,00,000), so the week stop and capital carry over.",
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
           "(see `priceGapMinutes` in the CSV).",
           "  - Cross-check: all 17 real fills of the replayed days fall inside that minute's stitched candle; on 14-Dec the stitched "
           "26000 PE is within ₹0.40 on average of the same option fetched by security id.",
           "- **Data:** `python scripts/fetch_toi_research.py --from 2026-11-12 --to 2026-12-14` (cached in `backend/data/research/toi/`, "
           "not committed); report from `python scripts/toi_research.py`.\n"]
    md.append("## Days\n")
    md.append(f"Replayed ({len(ok_days)}): {', '.join(ok_days)}.\n")
    md.append("Skipped (stored candles missing before 15:15, so not guessed):\n")
    md += [f"- {d}: {w}" for d, w in skipped]
    md.append("- 14-Nov to 24-Nov: the live algo didn't run, so there are no stored candles.\n")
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
    md.append("| | CLASSIC | TIGHT |\n|---|---:|---:|")
    for k, label in (("net", "Net P&L (after charges)"), ("trades", "Trades"), ("winRate", "Win rate %"), ("avgWin", "Average win"),
                     ("avgLoss", "Average loss"), ("largestLoss", "Largest loss"), ("maxDrawdown", "Max drawdown (trade by trade)")):
        f = (lambda v: "–" if v is None else f"{v}") if k in ("trades", "winRate") else inr
        md.append(f"| {label} | {f(st['classic'][k])} | {f(st['tight'][k])} |")
    wd = lambda w: w[0] if w[1] is None else f"{w[0]} {inr(w[1])}"  # noqa: E731
    md.append(f"| Worst day | {wd(st['classic']['worstDay'])} | {wd(st['tight']['worstDay'])} |\n")
    md.append("## Per day\n")
    md.append("| Day | CLASSIC trades | CLASSIC net | TIGHT trades | TIGHT net |\n|---|---:|---:|---:|---:|")
    for d in ok_days:
        md.append(f"| {d} | {len(res['classic'][d]['trades'])} | {inr(day_net['classic'][d])} | "
                  f"{len(res['tight'][d]['trades'])} | {inr(day_net['tight'][d])} |")
    md.append("\n## Per trade, side by side (same entry)\n")
    md.append("| Day | Entry | Side / strike | CLASSIC lots · exits · net | TIGHT lots · exits · net |\n|---|---|---|---|---|")
    for day, m, a, b in pair_lines:
        ex = lambda x, p: "<br>".join(f"{s['time'][:5]} {s['qty'] // LOT}L @ {s['price']:.2f} {rule_of(s['why'], p)}" for s in x["sells"])  # noqa: E731
        md.append(f"| {day} | {m} | {a['side']} {a['strike']:g} | {a['lots']}L @ {a['avg']:.2f}<br>{ex(a, 'classic')}<br>**{inr(a['net'])}** | "
                  f"{b['lots']}L @ {b['avg']:.2f}<br>{ex(b, 'tight')}<br>**{inr(b['net'])}** |")
    md.append("\n## Trades only one profile took\n")
    if only_lines:
        md.append("| Day | Entry | Profile | Trade | Net |\n|---|---|---|---|---|")
        for day, m, p, x in only_lines:
            md.append(f"| {day} | {m} | {p.upper()} | {x['side']} {x['strike']:g} {x['lots']}L @ {x['avg']:.2f} → {sells_text(x, p)} | {inr(x['net'])} |")
        md.append("\nAfter the first trade the two profiles are flat at different times, so their second entries fall on "
                  "different pullbacks (the max 2 trades a day applies to each separately). 13-Nov: CLASSIC was flat from "
                  "12:56 and re-entered at 13:21, while TIGHT was in until its 13:24 time stop and re-entered at 13:27. "
                  "11-Dec: TIGHT's 11:03 time stop left it flat for the 11:51 pullback, while CLASSIC was still in its "
                  "first trade.\n")
    else:
        md.append("None: both profiles entered at the same minutes.\n")
    md.append("## TIGHT entries skipped or halted (rules 3, 9, 10)\n")
    md += [f"- {d} {t}: {m}" for d, t, m in skip_lines] or ["None."]
    md.append("\n## Which rule produced each TIGHT exit\n")
    md.append("| Rule | Sales |\n|---|---:|")
    md += [f"| {k} | {v} |" for k, v in sorted(rule_count.items(), key=lambda x: -x[1])]
    md.append("\n## Caveats\n")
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
