"""
algo_adapters.py - each algo behind the common Algos hub API (algos_api.py). An adapter only reads the algo's own
records and calls its own service: no trading logic lives here. Settings: algo_settings.py (th_algo_settings).

Common shapes:
  summary   {name, category, state: running | stopped | stale | closed | off | token | error, stateText, halted,
             todayPnl, mtdPnl, open (one line) | None, lastEvent {ts, text} | None}
  event     {id, ts, type, side, scope, variant, setup, message}     scope: the index ("NIFTY", "ALL") or ""
  trade     {setup, side, instrument, lots, entryAt, entryPrice, exitAt, exitPrice, spotIn, spotOut, pnl, note}
  day row   {date, realized, charges, net, trades, wins, losses}
  settings  algo_settings.AlgoSettings.view(): {editable, fields [...], history [{ts, key, old, new, user}], note}
"""
from datetime import time as dtime

import algo_config as oib_cfg
import toi_algo_logic as TL
import toi_tight_config as tight_cfg
import trending_oi_algo_config as toi_cfg
from algo_reports import range_report, trade_points
from algo_settings import AlgoSettings, check

KEEP_NOTE = "New decisions use a change at once; an open trade keeps the stop and lots it was opened with."


def iso(ts):
    return ts.isoformat() if hasattr(ts, "isoformat") else ts


def state_of(mode, market_open, halted, stale, token, error=None):
    if mode == "off":
        return "off", "Off"
    if token:
        return "token", "Dhan token expired"
    if error:
        return "error", error
    if not market_open:
        return "closed", "Market closed" + (" · stopped" if halted else "")
    if halted:
        return "stopped", "Stopped (no new entries)"
    if stale:
        return "stale", "Feed stale"
    return "running", "Running"


def shown(v):
    """A setting's value in a log line: on / off for switches."""
    return ("on" if v else "off") if isinstance(v, bool) else v


def lots_text(n):
    return f"{n} lot{'s' if n != 1 else ''}"


def _f(group, key, label, **kw):
    return {"group": group, "key": key, "label": label, **kw}


# ===================================================================== Trending OI Algo
def toi_fields(d=None, extra=()):
    """The Trending OI Settings fields over the defaults d (the classic algo's by default); keys d doesn't have are
    left out, `extra` rows are added (Tight Exits)."""
    d = toi_cfg.DEFAULTS if d is None else d
    rows = [
        _f("Direction & no-trade", "toiStrengthMin", "Trending OI strength min %", max=100),
        _f("Direction & no-trade", "toiDotsMin", "Strength dots min", min=1, max=3),
        _f("Direction & no-trade", "flipLookbackMin", "No trade after a flip (min)", max=240),
        _f("Direction & no-trade", "weakDayFrom", "Weak-day check from"),
        _f("Direction & no-trade", "weakDayRangePct", "Weak day: range below %", max=10),
        _f("Direction & no-trade", "maxVwapDistPct", "Over-extended: from VWAP %", max=10),
        _f("Direction & no-trade", "rsiMaxCE", "RSI max for CE", max=100),
        _f("Direction & no-trade", "rsiMinPE", "RSI min for PE", max=100),
        _f("Entry & stop", "touchPts", "Pullback within (pts)", max=500),
        _f("Entry & stop", "entryLots", "Entry lots", min=1, max=50),
        _f("Entry & stop", "maxStopPct", "Skip when stop beyond %", max=10),
        _f("Entry & stop", "entryFrom", "Entries from"),
        _f("Entry & stop", "entryTo", "Entries until"),
        _f("Entry & stop", "maxTrades", "Trades per day", min=1, max=20),
        _f("Entry & stop", "dayLossStopPct", "Day loss stop % of capital", min=0.1, max=50),
        _f("Adds", "avgAddLots", "Averaging adds (lots)", max=50),
        _f("Adds", "avgMaxLots", "Averaging up to (lots)", max=100),
        _f("Adds", "pyrAddLots", "Pyramiding adds (lots)", max=50),
        _f("Adds", "pyrMaxLots", "Pyramiding up to (lots)", max=100),
        _f("Adds", "maxLots", "Never more than (lots)", min=1, max=100),
        _f("Adds", "addRiskMax", "Risk guard (₹)"),
        _f("Adds", "deltaFallback", "Delta without chain data", max=1),
        _f("Exits", "partialMinPts", "Partial level at least (pts)", max=1000),
        _f("Exits", "breakevenAtR", "Breakeven at (R) without levels", max=20),
        _f("Exits", "squareOff", "Square-off"),
        _f("Indicators", "candleMin", "Candle timeframe (min)", choices=[3, 5]),
        _f("Indicators", "supertrendPeriod", "Supertrend period", min=1, max=100),
        _f("Indicators", "supertrendMult", "Supertrend factor", min=0.1, max=20),
        _f("Indicators", "rsiPeriod", "RSI period", min=2, max=100),
        _f("Strike", "strikeFallback", "After 1 ITM, try", choices=["ATM", "2ITM"]),
    ]
    rows = [r for r in rows if r["key"] in d] + list(extra)
    for r in rows:
        v = d[r["key"]]
        r["default"] = v
        r["kind"] = ("bool" if isinstance(v, bool) else "list" if isinstance(v, list) else "time" if isinstance(v, str) else
                     "int" if isinstance(v, int) else "number")
    return rows


def toi_tight_fields():
    """Tight Exits: the classic fields it uses (no averaging sizes, no addRiskMax / breakevenAtR) + its own. The exit
    profile is fixed in toi_tight_config, never a field."""
    d = {k: v for k, v in tight_cfg.DEFAULTS.items() if k not in ("avgAddLots", "avgMaxLots", "addRiskMax")}
    extra = [
        _f("Adds", "averagingEnabled", "Averaging (adds against me)"),
        _f("Size & limits", "riskPerTradeMax", "Risk per trade (₹)", min=100, max=1000000),
        _f("Size & limits", "riskSkipNotSizeDown", "Skip a trade instead of sizing it down"),
        _f("Entry & stop", "maxStopPts", "Index stop at most (pts, 0 = no cap)", max=1000),
        _f("Size & limits", "dayProfitProtect", "Half risk once the day's net reaches (₹)", max=10000000),
        _f("Size & limits", "dayLossExit", "Day stop: exit all at loss (₹)", min=100, max=10000000),
        _f("Size & limits", "weekLossStop", "Week stop: no entries at loss (₹)", min=100, max=10000000),
        _f("Exits", "premiumStopPct", "Premium stop % below average (0 = off)", max=90),
        _f("Exits", "beAtR", "Breakeven at (R)", min=0.1, max=20),
        _f("Exits", "lock1AtR", "Lock 1 at (R)", min=0.1, max=20),
        _f("Exits", "lock1R", "Lock 1: index stop to entry + (R)", max=20),
        _f("Exits", "lock2AtR", "Lock 2 at (R)", min=0.1, max=20),
        _f("Exits", "lock2R", "Lock 2: index stop to entry + (R)", max=20),
        _f("Exits", "partialAtR", "Half out at (R) or the first level", min=0.1, max=20),
        _f("Exits", "finalTargetR", "Rest out at (R) or the second level", min=0.1, max=50),
        _f("Exits", "premiumTrailPct", "Premium trail % below the high", min=1, max=90),
        _f("Exits", "timeStopR", "Time stop: needs (R) in favour", max=20),
        _f("Exits", "timeStopMin", "Time stop: within (min, 0 = off)", max=375),
    ]
    return toi_fields(d, extra)


def toi_tight_cross(v):
    err = toi_cross(v)
    if err:
        return err
    if not v["beAtR"] < v["lock1AtR"] < v["lock2AtR"]:
        return "Ladder: breakeven R < lock 1 R < lock 2 R"
    if not (v["lock1R"] < v["lock1AtR"] and v["lock2R"] < v["lock2AtR"] and v["lock1R"] <= v["lock2R"]):
        return "Each lock must sit below its trigger (lock R < at R), lock 1 <= lock 2"
    if v["partialAtR"] >= v["finalTargetR"]:
        return "The half-out R must be below the final target R"
    return None


def toi_cross(v):
    if v["entryFrom"] >= v["entryTo"]:
        return "Entries from must be before Entries until"
    if v["entryTo"] > v["squareOff"]:
        return "Entries until must not be after the square-off"
    return None


class ToiAdapter:
    slug, name, category, rules_doc = "trending-oi", toi_cfg.STRATEGY_NAME, "intraday", "trending-oi-algo"
    live_variant = ""

    def __init__(self, svc):
        self.svc = svc
        self.settings = AlgoSettings(svc.toi.settings_store, self.slug, toi_fields(), toi_cross)

    def today(self):
        return self.svc.clock().date().isoformat()

    def owner_id(self):
        acc = self.svc.broker.account if self.svc.broker else self.svc.store.active_account(self.svc.cfg.ACCOUNT_NAME)
        st = self.svc.store.strategy(acc["strategy_id"]) if acc and acc.get("strategy_id") else None
        return st["user_id"] if st else None

    def summary(self):
        s = self.svc.status()
        st = s.get("state") or {}
        state, text = state_of(s["mode"], s["marketOpen"], s["halted"], s["stale"], s["tokenExpired"])
        today = (s.get("funds") or {}).get("dayPnl") or 0.0
        before = sum(r["net_pnl"] for r in self.svc.toi.summaries(self.today()[:7] + "-01", self.today()) if r["day"] < self.today())
        o = st.get("open")
        open_line = (f"{o['side']} {TL.fmt(o.get('strike'))} × {lots_text(o['lots'])} · stop index {o['stop']['dir']} "
                     f"{TL.fmt(o['stop']['price'])}") if o else None
        last = next((e for e in self.events(self.today()) if e["type"] != "heartbeat"), None)
        return {"name": self.name, "category": self.category, "state": state, "stateText": text, "halted": s["halted"],
                "todayPnl": round(today, 2), "mtdPnl": round(before + today, 2), "open": open_line,
                "lastEvent": last and {"ts": last["ts"], "text": last["message"]}}

    def events(self, day):
        """Newest first (by time, then id)."""
        rows = [{"id": e["id"], "ts": iso(e["ts"]), "type": e["type"], "side": e.get("side"), "scope": "", "variant": "",
                 "setup": "", "message": e["message"]} for e in self.svc.toi.events(day)]
        return sorted(rows, key=lambda r: (r["ts"], r["id"]), reverse=True)

    def trades(self, day):
        st = self.svc.toi.state(day) or (self.svc.state if day == self.today() else None) or {}
        rows = [self._trade(t, closed=True) for t in st.get("closed", [])]
        if st.get("open") and day == self.today():
            rows.append(self._trade(st["open"], closed=False))
        return rows

    @staticmethod
    def _trade(t, closed):
        adds = t.get("adds") or {}
        return {"setup": "Pullback", "side": t["side"], "instrument": f"NIFTY {TL.fmt(t.get('strike'))} {t['side']}",
                "lots": t.get("lots"), "entryAt": t.get("entryAt"), "entryPrice": t.get("avg"),
                "exitAt": t.get("exitAt") if closed else None, "exitPrice": None, "spotIn": t.get("entrySpot"),
                "spotOut": t.get("exitSpot") if closed else None, "pnl": t.get("pnl") if closed else None,
                "note": f"adds {adds.get('avg', 0)} avg / {adds.get('pyr', 0)} pyr · partials {t.get('partials', 0)}"
                        + ("" if closed else " · open")}

    def reports(self, from_day, to_day):
        days = [{"date": r["day"], "realized": r["gross_pnl"], "charges": r["charges"], "net": r["net_pnl"],
                 "trades": r["trades"], "wins": r["wins"], "losses": r["losses"]} for r in self.svc.toi.summaries(from_day, to_day)]
        pnls = [t["pnl"] for st in self.svc.toi.states_between(from_day, to_day).values() for t in st.get("closed", [])
                if t.get("pnl") is not None]
        return days, pnls

    def settings_view(self):
        return self.settings.view(KEEP_NOTE)

    def save_settings(self, changes, user):
        clean = check(self.settings.fields, changes)
        err = toi_cross({**self.settings.values(), **clean})
        if err:
            raise ValueError(err)
        self.svc.set_settings(clean, who=user)  # saves (th_algo_settings + its log) and writes the decision-log line

    def stop(self, exit_all, user):
        self.svc.stop(exit_all=exit_all, who=user)

    def resume(self, user):
        self.svc.resume(who=user)


class ToiTightAdapter(ToiAdapter):
    """Trending OI Algo – Tight Exits: the same service class on its own config, account, tables and settings."""
    slug, name, rules_doc = tight_cfg.SLUG, tight_cfg.STRATEGY_NAME, "trending-oi-algo-tight"

    def __init__(self, svc):
        self.svc = svc
        self.settings = AlgoSettings(svc.toi.settings_store, self.slug, toi_tight_fields(), toi_tight_cross)

    def save_settings(self, changes, user):
        clean = check(self.settings.fields, changes)
        err = toi_tight_cross({**self.settings.values(), **clean})
        if err:
            raise ValueError(err)
        self.svc.set_settings(clean, who=user)


# ===================================================================== OI Breakout Algo
def _hm(t):
    return f"{t:%H:%M}"


def _time(s):
    h, m = map(int, s.split(":"))
    return dtime(h, m)


def _put(attr, idx):
    """Setter for one end of a tuple (RSI bands)."""
    def set_(c, v):
        t = list(getattr(c, attr))
        t[idx] = v
        setattr(c, attr, tuple(t))
    return set_


# key -> (read from algo_config, write into algo_config). Values on the page / in the table are JSON ("HH:MM" times).
OIB_ATTRS = {
    "entryFrom": (lambda c: _hm(c.ENTRY_FROM), lambda c, v: setattr(c, "ENTRY_FROM", _time(v))),
    "entryTo": (lambda c: _hm(c.ENTRY_TO), lambda c, v: setattr(c, "ENTRY_TO", _time(v))),
    "lots": (lambda c: c.LOTS, lambda c, v: setattr(c, "LOTS", v)),
    "maxTradesPerIndex": (lambda c: c.MAX_TRADES_PER_INDEX, lambda c, v: setattr(c, "MAX_TRADES_PER_INDEX", v)),
    "stopAfterWin": (lambda c: c.STOP_AFTER_WIN, lambda c, v: setattr(c, "STOP_AFTER_WIN", v)),
    "dayLossStopPct": (lambda c: c.DAY_LOSS_STOP_PCT, lambda c, v: setattr(c, "DAY_LOSS_STOP_PCT", v)),
    "premiumStopPct": (lambda c: c.PREMIUM_STOP_PCT, lambda c, v: setattr(c, "PREMIUM_STOP_PCT", v)),
    "premiumTargetPct": (lambda c: c.PREMIUM_TARGET_PCT, lambda c, v: setattr(c, "PREMIUM_TARGET_PCT", v)),
    "toiStrengthMin": (lambda c: c.TOI_STRENGTH_MIN, lambda c, v: setattr(c, "TOI_STRENGTH_MIN", v)),
    "rsiCeMin": (lambda c: c.RSI_CE[0], _put("RSI_CE", 0)),
    "rsiCeMax": (lambda c: c.RSI_CE[1], _put("RSI_CE", 1)),
    "rsiPeMin": (lambda c: c.RSI_PE[0], _put("RSI_PE", 0)),
    "rsiPeMax": (lambda c: c.RSI_PE[1], _put("RSI_PE", 1)),
    "bufferNifty": (lambda c: c.BUFFER["NIFTY"], lambda c, v: c.BUFFER.__setitem__("NIFTY", v)),
    "bufferBanknifty": (lambda c: c.BUFFER["BANKNIFTY"], lambda c, v: c.BUFFER.__setitem__("BANKNIFTY", v)),
    "pullbackCandles": (lambda c: c.PULLBACK_CANDLES, lambda c, v: setattr(c, "PULLBACK_CANDLES", v)),
    "continuationAfter": (lambda c: c.CONTINUATION_AFTER, lambda c, v: setattr(c, "CONTINUATION_AFTER", v)),
    "minRangeNifty": (lambda c: c.MIN_RANGE_WIDTH["NIFTY"], lambda c, v: c.MIN_RANGE_WIDTH.__setitem__("NIFTY", v)),
    "minRangeBanknifty": (lambda c: c.MIN_RANGE_WIDTH["BANKNIFTY"], lambda c, v: c.MIN_RANGE_WIDTH.__setitem__("BANKNIFTY", v)),
    "rangeTradesPerLevel": (lambda c: c.RANGE_TRADES_PER_LEVEL or 0, lambda c, v: setattr(c, "RANGE_TRADES_PER_LEVEL", v or None)),
    "rangeBlockBroken": (lambda c: c.RANGE_BLOCK_BROKEN, lambda c, v: setattr(c, "RANGE_BLOCK_BROKEN", v)),
    "armOnStopCandle": (lambda c: c.ARM_ON_STOP_CANDLE, lambda c, v: setattr(c, "ARM_ON_STOP_CANDLE", v)),
}
OIB_DEFAULTS = {k: get(oib_cfg) for k, (get, _set) in OIB_ATTRS.items()}  # algo_config.py as written


def oib_fields():
    rows = [
        _f("Entries", "entryFrom", "Entries from", kind="time"),
        _f("Entries", "entryTo", "Entries until", kind="time"),
        _f("Entries", "lots", "Lots per trade", kind="int", min=1, max=20),
        _f("Entries", "maxTradesPerIndex", "Trades per index per day", kind="int", min=1, max=10),
        _f("Entries", "stopAfterWin", "A win ends the index's day", kind="bool"),
        _f("Entries", "dayLossStopPct", "Day loss stop % of capital", kind="number", min=0.1, max=50),
        _f("Exits", "premiumStopPct", "Premium stop %", kind="number", min=1, max=90),
        _f("Exits", "premiumTargetPct", "Premium target %", kind="number", min=1, max=500),
        _f("Filters", "toiStrengthMin", "Trending OI strength min %", kind="number", max=100),
        _f("Filters", "rsiCeMin", "RSI for CE: from", kind="number", max=100),
        _f("Filters", "rsiCeMax", "RSI for CE: to", kind="number", max=100),
        _f("Filters", "rsiPeMin", "RSI for PE: from", kind="number", max=100),
        _f("Filters", "rsiPeMax", "RSI for PE: to", kind="number", max=100),
        _f("Setups", "bufferNifty", "Break buffer NIFTY (pts)", kind="number", max=200),
        _f("Setups", "bufferBanknifty", "Break buffer BANKNIFTY (pts)", kind="number", max=500),
        _f("Setups", "pullbackCandles", "Pullback within (candles)", kind="int", min=1, max=30),
        _f("Setups", "continuationAfter", "Continuation after (candles, C)", kind="int", min=1, max=30),
        _f("Setups", "minRangeNifty", "Range min width NIFTY (pts)", kind="number", max=2000),
        _f("Setups", "minRangeBanknifty", "Range min width BANKNIFTY (pts)", kind="number", max=5000),
        _f("Setups", "rangeTradesPerLevel", "Range trades per level (0 = no limit)", kind="int", max=10),
        _f("Setups", "rangeBlockBroken", "No range trade at a broken level", kind="bool"),
        _f("Setups", "armOnStopCandle", "A break on the stop candle arms", kind="bool"),
    ]
    for r in rows:
        r["default"] = OIB_DEFAULTS[r["key"]]
    fixed = [("Live variant (env ALGO_VARIANT)", oib_cfg.RULE_VARIANT), ("Levels lock at", _hm(oib_cfg.LEVELS_AT)),
             ("Square-off", _hm(oib_cfg.SQUARE_OFF)), ("Candles (min)", oib_cfg.CANDLE_MIN),
             ("Capital (₹)", oib_cfg.CAPITAL), ("Account", oib_cfg.ACCOUNT_NAME)]
    rows += [_f("Fixed (set in code)", f"fixed{i}", label, kind="text", default=v, readOnly=True) for i, (label, v) in enumerate(fixed)]
    return rows


def oib_cross(v):
    if v["entryFrom"] >= v["entryTo"]:
        return "Entries from must be before Entries until"
    if v["entryTo"] > _hm(oib_cfg.SQUARE_OFF):
        return "Entries until must not be after the square-off"
    if v["rsiCeMin"] >= v["rsiCeMax"] or v["rsiPeMin"] >= v["rsiPeMax"]:
        return "an RSI band's from must be below its to"
    return None


def apply_oib(values):
    """Writes the merged values into algo_config, which the OI breakout logic reads at each decision."""
    for k, v in values.items():
        if k in OIB_ATTRS:
            OIB_ATTRS[k][1](oib_cfg, v)


class OiBreakoutAdapter:
    slug, name, category, rules_doc = "oi-breakout", "OI Breakout Algo", "intraday", "oi-breakout"

    def __init__(self, algo, settings_store):
        self.algo = algo
        self.settings = AlgoSettings(settings_store, self.slug, oib_fields(), oib_cross)
        apply_oib(self.settings.values())

    @property
    def live_variant(self):
        return self.algo.variant

    def today(self):
        return self.algo.clock().date().isoformat()

    def owner_id(self):
        return self.algo.owner_id()

    def summary(self):
        s = self.algo.status()
        m = s["meta"]
        h = m.get("health") or {}
        market_open = bool(m.get("tradingDay")) and self.algo.in_session(self.algo.clock())
        halted = any(i.get("stopped") for i in s["indices"])
        state, text = state_of(m["mode"], market_open, halted, h.get("state") == "stale", m.get("tokenExpired"),
                               h.get("reason") if h.get("state") == "error" and market_open else None)
        today = (m.get("funds") or {}).get("dayPnl") or 0.0
        before = sum((r.get("net_pnl") or 0) for r in self.algo.store.algo_summaries(self.today()[:7] + "-01", self.today())
                     if r.get("is_live") and str(r["trade_date"]) < self.today())
        opens = [f"{i['open'].get('option') or i['symbol'] + ' ' + i['open']['side']} × {lots_text(i['open'].get('lots') or oib_cfg.LOTS)}"
                 for i in s["indices"] if i.get("open")]
        last = next((e for e in self.events(self.today(), live_only=True) if e["type"] != "heartbeat"), None)
        return {"name": self.name, "category": self.category, "state": state, "stateText": text, "halted": halted,
                "todayPnl": round(today, 2), "mtdPnl": round(before + today, 2), "open": " · ".join(opens) or None,
                "lastEvent": last and {"ts": last["ts"], "text": last["message"]}}

    def events(self, day, live_only=False):
        rows = self.algo.store.algo_events(day, variant=self.algo.variant if live_only else None)
        out = []
        for n, e in enumerate(rows):
            if e["type"] == "candle":
                continue
            d = e.get("details") or {}
            out.append({"id": n + 1, "ts": iso(e["ts"]), "type": e["type"], "side": (d.get("trade") or {}).get("side") or d.get("side"),
                        "scope": "ALL" if e["index"] == "*" else e["index"],
                        "variant": "" if e["index"] == "*" else e["variant"], "setup": e.get("setup") or "", "message": e["message"]})
        return sorted(out, key=lambda r: (r["ts"], r["id"]), reverse=True)

    def trades(self, day):
        rows = []
        for (ix, var), st in sorted(self.algo.store.algo_states(day).items()):
            if var != self.algo.variant:
                continue
            rows += [self._trade(ix, t, closed=True) for t in st.get("closed", [])]
            if st.get("open") and day == self.today() and st["open"].get("entryAt"):
                rows.append(self._trade(ix, st["open"], closed=False))
        return sorted(rows, key=lambda r: r["entryAt"] or "")

    @staticmethod
    def _trade(ix, t, closed):
        return {"setup": t.get("setup") or "", "side": t.get("side"), "instrument": t.get("option") or f"{ix} {t.get('side')}",
                "lots": t.get("lots") or oib_cfg.LOTS, "entryAt": (t.get("entryAt") or "")[:5] or None,
                "entryPrice": t.get("entryPrice"), "exitAt": ((t.get("exitAt") or "")[:5] or None) if closed else None,
                "exitPrice": t.get("exitPrice") if closed else None, "spotIn": t.get("entrySpotLive") or t.get("entrySpot"),
                "spotOut": t.get("exitSpot") if closed else None, "pnl": t.get("pnl") if closed else None,
                "note": f"{trade_points(t):+.2f} pts · {t.get('exitReason') or ''}" if closed else "open"}

    def reports(self, from_day, to_day):
        r = range_report(self.algo.store, from_day, to_day, None, self.algo.variant)
        days = [{"date": d["trade_date"], "realized": d["gross_pnl"] or 0.0, "charges": d["charges"] or 0.0,
                 "net": d["net_pnl"] or 0.0, "trades": d["entries"], "wins": d["wins"], "losses": d["losses"]}
                for d in r["days"]]
        return days, [t["pnl"] for t in r["trades"] if t.get("pnl") is not None]

    def settings_view(self):
        return self.settings.view(KEEP_NOTE + " The live variant and the shadows use the same values.")

    def save_settings(self, changes, user):
        now = self.algo.clock()
        with self.algo.lock:
            diff = self.settings.change(changes, user, now)
            apply_oib(self.settings.values())
        label = {f["key"]: f["label"] for f in self.settings.fields}
        for k, (old, new) in diff.items():
            self.algo.record("*", "settings", f"Setting {label[k]}: {shown(old)} -> {shown(new)}" + (f" (by {user})" if user else "")
                             + "; open trades keep their stop and lots", now=now, data={"key": k, "old": old, "new": new})

    def stop(self, exit_all, user):
        self.algo.stop(exit_all=exit_all, who=user)

    def resume(self, user):
        self.algo.resume(who=user)


# ===================================================================== ORB Algo
def orb_fields():
    import orb_config as orb_cfg
    d = orb_cfg.DEFAULTS
    rows = [
        _f("Setups", "b60On", "60m Breakout", kind="bool"),
        _f("Setups", "r30On", "30m Retest", kind="bool"),
        _f("Setups", "v5On", "5m Reversal", kind="bool"),
        _f("Rules", "orSizePct", "OR size limit (% of the open)", kind="number", min=0.05, max=5),
        _f("Rules", "entryBefore", "60m / 5m: signal before", kind="time"),
        _f("Rules", "retestWithinMin", "30m: retest within (min)", kind="int", min=1, max=300),
        _f("Orders & risk", "lots", "Lots per setup", kind="int", min=1, max=20),
        _f("Orders & risk", "dayLossStopPct", "Day loss stop % of capital", kind="number", min=0.1, max=50),
        _f("Orders & risk", "squareOff", "Exit everything at", kind="time"),
        _f("Orders & risk", "strikeFallback", "1 ITM not liquid: try", kind="list", choices=["ATM", "2ITM"]),
    ]
    for r in rows:
        r["default"] = d[r["key"]]
    fixed = [("Instrument", "NIFTY weekly options"), ("Candles", "1 min, on closes"),
             ("Capital (₹)", orb_cfg.CAPITAL), ("Account", orb_cfg.ACCOUNT_NAME)]
    rows += [_f("Fixed (set in code)", f"fixed{i}", label, kind="text", default=v, readOnly=True) for i, (label, v) in enumerate(fixed)]
    return rows


def orb_cross(v):
    if not "09:20" <= v["entryBefore"] <= v["squareOff"]:
        return "the signal limit must be between 09:20 and the exit time"
    if not "10:16" <= v["squareOff"] <= "15:29":
        return "Exit everything at: between 10:16 and 15:29"
    return None


class OrbAdapter:
    slug, name, category, rules_doc = "orb", "ORB Algo", "intraday", "orb"
    live_variant = ""

    def __init__(self, svc):
        import orb_config as orb_cfg
        self.svc, self.cfg = svc, orb_cfg
        self.settings = AlgoSettings(svc.orb.settings_store, self.slug, orb_fields(), orb_cross)

    def today(self):
        return self.svc.clock().date().isoformat()

    def owner_id(self):
        acc = self.svc.broker.account if self.svc.broker else self.svc.store.active_account(self.cfg.ACCOUNT_NAME)
        st = self.svc.store.strategy(acc["strategy_id"]) if acc and acc.get("strategy_id") else None
        return st["user_id"] if st else None

    def summary(self):
        s = self.svc.status()
        state, text = state_of(s["mode"], s["marketOpen"], s["halted"], s["stale"], s["tokenExpired"])
        today = (s.get("funds") or {}).get("dayPnl") or 0.0
        before = sum(r["net_pnl"] for r in self.svc.orb.summaries(self.today()[:7] + "-01", self.today()) if r["day"] < self.today())
        opens = [f"{o['name']}: {o['side']} {TL.fmt(o.get('strike'))} × {lots_text(o['lots'])} · stop {TL.fmt(o['stop'])}"
                 for o in s["open"]]
        last = next((e for e in self.events(self.today()) if e["type"] != "heartbeat"), None)
        return {"name": self.name, "category": self.category, "state": state, "stateText": text, "halted": s["halted"],
                "todayPnl": round(today, 2), "mtdPnl": round(before + today, 2), "open": " · ".join(opens) or None,
                "lastEvent": last and {"ts": last["ts"], "text": last["message"]}}

    def events(self, day):
        names = {k: n for k, (n, _m) in self.cfg.SETUPS.items()}
        rows = [{"id": e["id"], "ts": iso(e["ts"]), "type": e["type"], "side": e.get("side"), "scope": "", "variant": "",
                 "setup": names.get(e.get("setup") or "", ""), "message": e["message"]} for e in self.svc.orb.events(day)]
        return sorted(rows, key=lambda r: (r["ts"], r["id"]), reverse=True)

    def trades(self, day):
        st = self.svc.orb.state(day) or (self.svc.state if day == self.today() else None) or {}
        rows = [self._trade(t, True) for t in st.get("closed", [])]
        if day == self.today():
            rows += [self._trade(o, False) for o in self.svc.open_view()]
        return sorted(rows, key=lambda r: r["entryAt"] or "")

    @staticmethod
    def _trade(t, closed):
        pts = t.get("points") if closed else t.get("pointsNow")
        return {"setup": t.get("name") or t.get("setup"), "side": t["side"],
                "instrument": f"NIFTY {TL.fmt(t.get('strike'))} {t['side']}", "lots": t.get("lots"), "entryAt": t.get("entryAt"),
                "entryPrice": t.get("entryPrice"), "exitAt": t.get("exitAt") if closed else None,
                "exitPrice": t.get("exitPrice") if closed else None, "spotIn": t.get("entrySpot"),
                "spotOut": t.get("exitSpot") if closed else None, "pnl": t.get("pnl") if closed else None,
                "note": (f"{pts:+.2f} pts" if pts is not None else "– pts") + (f" · {t.get('exitReason')}" if closed else " · open")}

    def reports(self, from_day, to_day):
        days = {}
        for r in self.svc.orb.summaries(from_day, to_day):
            d = days.setdefault(r["day"], {"date": r["day"], "realized": 0.0, "charges": 0.0, "net": 0.0, "trades": 0, "wins": 0, "losses": 0})
            d["realized"] += r["gross_pnl"]
            d["charges"] += r["charges"]
            d["net"] += r["net_pnl"]
            for k in ("trades", "wins", "losses"):
                d[k] += r[k]
        rows = [{**d, **{k: round(d[k], 2) for k in ("realized", "charges", "net")}} for d in sorted(days.values(), key=lambda x: x["date"])]
        pnls = [round((t.get("pnl") or 0) - (t.get("charges") or 0), 2) for st in self.svc.orb.states_between(from_day, to_day).values()
                for t in st.get("closed", []) if t.get("pnl") is not None]
        return rows, pnls

    def breakdown(self, from_day, to_day):
        """Each setup's own result over the range (trades, wins, losses, spot points, net P&L)."""
        out = {k: {"key": k, "name": n, "trades": 0, "wins": 0, "losses": 0, "points": 0.0, "net": 0.0}
               for k, (n, _m) in self.cfg.SETUPS.items()}
        for r in self.svc.orb.summaries(from_day, to_day):
            b = out.get(r["setup"])
            if b:
                for k in ("trades", "wins", "losses"):
                    b[k] += r[k]
                b["points"] = round(b["points"] + r["points"], 2)
                b["net"] = round(b["net"] + r["net_pnl"], 2)
        return list(out.values())

    def overview(self):
        s = self.svc.status()
        st = s.get("state") or {}
        return {"asOf": s["asOf"], "spot": s["spot"], "expiry": s["expiry"], "dayOpen": st.get("dayOpen"),
                "ors": st.get("ors") or {}, "setups": [{k: v for k, v in x.items() if k != "open"} for x in (st.get("setups") or {}).values()],
                "open": s["open"], "closed": st.get("closed", []), "trades": st.get("trades", 0),
                "settings": s["settings"], "funds": s["funds"], "mode": s["mode"], "stale": s["stale"],
                "tokenExpired": s["tokenExpired"]}

    def settings_view(self):
        return self.settings.view(KEEP_NOTE + " A setup switched off stops at its next candle.")

    def save_settings(self, changes, user):
        clean = check(self.settings.fields, changes)
        err = orb_cross({**self.settings.values(), **clean})
        if err:
            raise ValueError(err)
        self.svc.set_settings(clean, who=user)

    def stop(self, exit_all, user):
        self.svc.stop(exit_all=exit_all, who=user)

    def resume(self, user):
        self.svc.resume(who=user)


# ===================================================================== ORB Quick (docs/strategies/orb-quick.md)
def orb_quick_fields():
    import orb_quick_config as q
    d = q.DEFAULTS
    rows = [
        _f("Rules", "orMinutes", "Opening range (min from 09:15)", kind="int", min=1, max=120),
        _f("Rules", "breakoutBufferPts", "Breakout buffer (NIFTY spot points)", kind="number", min=0, max=200),
        _f("Rules", "targetPts", "Target (premium points)", kind="number", min=0.5, max=500),
        _f("Rules", "stopPts", "Stop-loss (premium points)", kind="number", min=0.5, max=500),
        _f("Rules", "maxTrades", "Max trades a day (2 = + reversal)", kind="int", min=1, max=2),
        _f("Orders & risk", "strikeOffset", "Strikes in the money (1 = 1 ITM)", kind="int", min=0, max=5),
        _f("Orders & risk", "lots", "Lots per trade", kind="int", min=1, max=50),
        _f("Orders & risk", "dayLossStopPct", "Day loss stop % of capital", kind="number", min=0.1, max=50),
        _f("Orders & risk", "squareOff", "Exit everything at", kind="time"),
    ]
    for r in rows:
        r["default"] = d[r["key"]]
    fixed = [("Instrument", "NIFTY weekly options"), ("Candles", "1 min, on closes; exits on premium ticks"),
             ("Capital (₹)", q.CAPITAL), ("Account", q.ACCOUNT_NAME)]
    rows += [_f("Fixed (set in code)", f"fixed{i}", label, kind="text", default=v, readOnly=True) for i, (label, v) in enumerate(fixed)]
    return rows


def orb_quick_cross(v):
    end = 9 * 60 + 15 + int(v["orMinutes"])  # the first signal candle
    if not f"{end // 60:02d}:{end % 60:02d}" < v["squareOff"] <= "15:29":
        return "Exit everything at: after the opening range and at most 15:29"
    return None


class OrbQuickAdapter:
    slug, name, category, rules_doc = "orb-quick", "ORB Quick", "intraday", "orb-quick"
    live_variant = ""

    def __init__(self, svc):
        import orb_quick_config as q
        self.svc, self.cfg = svc, q
        self.settings = AlgoSettings(svc.orb.settings_store, self.slug, orb_quick_fields(), orb_quick_cross)

    def today(self):
        return self.svc.clock().date().isoformat()

    def owner_id(self):
        acc = self.svc.broker.account if self.svc.broker else self.svc.store.active_account(self.cfg.ACCOUNT_NAME)
        st = self.svc.store.strategy(acc["strategy_id"]) if acc and acc.get("strategy_id") else None
        return st["user_id"] if st else None

    def summary(self):
        s = self.svc.status()
        state, text = state_of(s["mode"], s["marketOpen"], s["halted"], s["stale"], s["tokenExpired"])
        today = (s.get("funds") or {}).get("dayPnl") or 0.0
        before = sum(r["net_pnl"] for r in self.svc.orb.summaries(self.today()[:7] + "-01", self.today()) if r["day"] < self.today())
        opens = [f"{o['name']}: {o['side']} {TL.fmt(o.get('strike'))} × {lots_text(o['lots'])} · target {TL.fmt(o.get('target'))} "
                 f"· stop {TL.fmt(o.get('stop'))}" for o in s["open"]]
        last = next((e for e in self.events(self.today()) if e["type"] != "heartbeat"), None)
        return {"name": self.name, "category": self.category, "state": state, "stateText": text, "halted": s["halted"],
                "todayPnl": round(today, 2), "mtdPnl": round(before + today, 2), "open": " · ".join(opens) or None,
                "lastEvent": last and {"ts": last["ts"], "text": last["message"]}}

    def events(self, day):
        rows = [{"id": e["id"], "ts": iso(e["ts"]), "type": e["type"], "side": e.get("side"), "scope": "", "variant": "",
                 "setup": self.cfg.TRADES.get(e.get("setup") or "", ""), "message": e["message"]} for e in self.svc.orb.events(day)]
        return sorted(rows, key=lambda r: (r["ts"], r["id"]), reverse=True)

    def trades(self, day):
        st = self.svc.orb.state(day) or (self.svc.state if day == self.today() else None) or {}
        rows = [self._trade(t, True) for t in st.get("closed", [])]
        if day == self.today():
            rows += [self._trade(o, False) for o in self.svc.status()["open"]]
        return sorted(rows, key=lambda r: r["entryAt"] or "")

    @staticmethod
    def _trade(t, closed):
        pts = t.get("points") if closed else t.get("pointsNow")
        prem = t.get("premiumPts") if closed else (None if t.get("ltp") is None or t.get("entryPrice") is None
                                                   else round(t["ltp"] - t["entryPrice"], 2))
        note = [f"{'–' if prem is None else f'{prem:+.2f}'} premium pts", f"{'–' if pts is None else f'{pts:+.2f}'} spot pts",
                f"best {TL.fmt(t.get('best'))}"]
        note.append(t.get("exitReason") or "" if closed else "open")
        return {"setup": t.get("name") or t.get("trade"), "side": t["side"],
                "instrument": f"NIFTY {TL.fmt(t.get('strike'))} {t['side']}", "lots": t.get("lots"), "entryAt": t.get("entryAt"),
                "entryPrice": t.get("entryPrice"), "exitAt": t.get("exitAt") if closed else None,
                "exitPrice": t.get("exitPrice") if closed else None, "spotIn": t.get("entrySpot"),
                "spotOut": t.get("exitSpot") if closed else None, "pnl": t.get("pnl") if closed else t.get("pnl"),
                "note": " · ".join(note)}

    def reports(self, from_day, to_day):
        days = {}
        for r in self.svc.orb.summaries(from_day, to_day):
            d = days.setdefault(r["day"], {"date": r["day"], "realized": 0.0, "charges": 0.0, "net": 0.0, "trades": 0, "wins": 0, "losses": 0})
            d["realized"] += r["gross_pnl"]
            d["charges"] += r["charges"]
            d["net"] += r["net_pnl"]
            for k in ("trades", "wins", "losses"):
                d[k] += r[k]
        rows = [{**d, **{k: round(d[k], 2) for k in ("realized", "charges", "net")}} for d in sorted(days.values(), key=lambda x: x["date"])]
        pnls = [round((t.get("pnl") or 0) - (t.get("charges") or 0), 2) for st in self.svc.orb.states_between(from_day, to_day).values()
                for t in st.get("closed", []) if t.get("pnl") is not None]
        return rows, pnls

    def breakdown(self, from_day, to_day):
        """Breakout and reversal results over the range (trades, wins, losses, spot points, net P&L)."""
        out = {k: {"key": k, "name": n, "trades": 0, "wins": 0, "losses": 0, "points": 0.0, "net": 0.0}
               for k, n in self.cfg.TRADES.items()}
        for r in self.svc.orb.summaries(from_day, to_day):
            b = out.get(r["setup"])
            if b:
                for k in ("trades", "wins", "losses"):
                    b[k] += r[k]
                b["points"] = round(b["points"] + r["points"], 2)
                b["net"] = round(b["net"] + r["net_pnl"], 2)
        return list(out.values())

    def overview(self):
        s = self.svc.status()
        st = s.get("state") or {}
        return {"asOf": s["asOf"], "spot": s["spot"], "expiry": s["expiry"], "dayOpen": st.get("dayOpen"),
                "or": st.get("or"), "slots": list((st.get("slots") or {}).values()), "open": s["open"],
                "closed": st.get("closed", []), "trades": st.get("trades", 0), "settings": s["settings"], "funds": s["funds"],
                "mode": s["mode"], "stale": s["stale"], "halted": s["halted"], "tokenExpired": s["tokenExpired"]}

    def settings_view(self):
        return self.settings.view(KEEP_NOTE.replace("the stop and lots", "its target, stop and lots"))

    def save_settings(self, changes, user):
        clean = check(self.settings.fields, changes)
        err = orb_quick_cross({**self.settings.values(), **clean})
        if err:
            raise ValueError(err)
        self.svc.set_settings(clean, who=user)

    def stop(self, exit_all, user):
        self.svc.stop(exit_all=exit_all, who=user)

    def resume(self, user):
        self.svc.resume(who=user)
