"""
toi_tight_adapter.py - the Algos hub adapter of the Trending OI Algo – Tight Exits (ADR 0019): its Settings fields
(the classic Trending OI fields it uses + its own; the exit profile is never a field) with the ladder cross-checks,
and ToiTightAdapter, the classic ToiAdapter (algo_adapters.py, untouched) on the tight service, slug and account.
"""
import toi_tight_config as tight_cfg
from algo_adapters import ToiAdapter, _f, toi_cross
from algo_settings import AlgoSettings, check


def _fields(d, extra=()):
    """The Trending OI Settings fields over the defaults d (the classic algo's by default); keys d doesn't have are
    left out, `extra` rows are added (Tight Exits)."""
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
    return _fields(d, extra)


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


class ToiTightAdapter(ToiAdapter):
    """Trending OI Algo – Tight Exits: the same service class on its own config, account, tables and settings."""
    slug, name, rules_doc = tight_cfg.SLUG, tight_cfg.STRATEGY_NAME, "trending-oi-algo-tight"

    def owner_id(self):
        acc = self.svc.broker.account if self.svc.broker else self.svc.store.active_account(tight_cfg.ACCOUNT_NAME)
        st = self.svc.store.strategy(acc["strategy_id"]) if acc and acc.get("strategy_id") else None
        return st["user_id"] if st else None

    def __init__(self, svc):
        self.svc = svc
        self.settings = AlgoSettings(svc.toi.settings_store, self.slug, toi_tight_fields(), toi_tight_cross)

    def save_settings(self, changes, user):
        clean = check(self.settings.fields, changes)
        err = toi_tight_cross({**self.settings.values(), **clean})
        if err:
            raise ValueError(err)
        self.svc.set_settings(clean, who=user)
