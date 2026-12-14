"""
toi_tight_config.py - the "Trending OI Algo – Tight Exits" (rules: docs/strategies/trending-oi-algo-tight.md, ADR 0019).
PAPER TRADING ONLY.

The same entries as the Trending OI Algo (its DEFAULTS are copied, so a change to the classic algo's defaults reaches
both), new exits: a premium stop, risk-based size, no averaging, a profit-lock ladder, one partial at 1R or the first
level, a final target, a premium trail, a time stop, a hard day stop, a week stop and half risk after a good day.
Every number below is a setting on the algo's Settings page (changes logged old -> new). EXIT_PROFILE is NOT a setting:
it is fixed here and passed to the rules by the service (toi_algo_logic reads s["exitProfile"]).
Mode: env TOI_TIGHT_MODE = "paper" (default) | "signals" | "off".
"""
import os

from trending_oi_algo_config import (DEFAULTS as CLASSIC, LEVEL_RANGE, LEVELS_AT, MODES, STALE_NO_ENTRY_SEC, SYMBOL,  # noqa: F401
                                     hhmm)

MODE = os.getenv("TOI_TIGHT_MODE", "paper").strip().lower()
if MODE not in MODES:
    MODE = "signals"  # an unknown value never places orders

EXIT_PROFILE = "tight"
SLUG = "trending-oi-tight"
TABLE_PREFIX = "toi_tight"  # toi_tight_events / _state / _candles / _daily_summary
FEED_OWNER = "toi_tight"
STRATEGY_NAME = ACCOUNT_NAME = "Trending OI Algo – Tight Exits"
CAPITAL = 500000.0

DEFAULTS = {
    **{k: v for k, v in CLASSIC.items() if k != "breakevenAtR"},  # the 1R breakeven is the ladder's beAtR here
    # adds (rule 4): no averaging; pyramiding +1 up to 4 lots, each add within riskPerTradeMax (nearest stop)
    "averagingEnabled": False,
    # size (rules 3, 11)
    "riskPerTradeMax": 5000.0,    # ₹: lots = min(entryLots, floor(this / est. loss per lot)); 0 lots -> no entry
    "dayProfitProtect": 8000.0,   # ₹: once the day's net reaches this, a new entry sizes on half riskPerTradeMax
    "riskSkipNotSizeDown": False, # True: a trade that fits fewer than entryLots is skipped instead of sized down
    "maxStopPts": 0.0,            # index stop = the nearer of the day low / high and entry -/+ this many points; 0 = no cap
    # stops (rules 2, 5)
    "premiumStopPct": 25.0,       # exit all when the option LTP <= average x (1 - this %); 0 = off
    "beAtR": 0.75,                # in favour by this many R: breakeven (option LTP <= average exits)
    "lock1AtR": 1.5,              # in favour by this many R: the index stop moves to entry + lock1R in favour
    "lock1R": 0.5,
    "lock2AtR": 2.0,              # ... and at lock2AtR to entry + lock2R in favour
    "lock2R": 1.0,
    # partial and runner (rules 6, 7)
    "partialAtR": 1.0,            # first partial at this many R or the first usable level, whichever comes first
    "finalTargetR": 2.5,          # the rest exits at the second usable level or this many R, whichever comes first
    "premiumTrailPct": 20.0,      # after the partial: exit when the option LTP <= highest LTP x (1 - this %)
    # time stop (rule 8)
    "timeStopR": 0.5,             # not in favour by this many R ...
    "timeStopMin": 45,            # ... within this many minutes of the entry fill: exit all; 0 = off
    # day / week stops (rules 9, 10)
    "dayLossExit": 6000.0,        # ₹: day P&L (realized + unrealized - charges) <= -this: exit all, no more entries today
    "weekLossStop": 10000.0,      # ₹: net since Monday <= -this: no new entries until next Monday
}


def merged(overrides=None):
    """DEFAULTS with the page's saved overrides (unknown keys ignored)."""
    out = dict(DEFAULTS)
    for k, v in (overrides or {}).items():
        if k in DEFAULTS:
            out[k] = v
    return out
