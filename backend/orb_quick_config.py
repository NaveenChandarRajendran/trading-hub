"""
orb_quick_config.py - every number ORB Quick uses (rules: docs/strategies/orb-quick.md). PAPER TRADING ONLY.

DEFAULTS are the values below; the page's Settings can override them (th_algo_settings, slug "orb-quick"; every change
logged with old -> new, the time and the user). New decisions use a change at once; an open trade keeps its target,
stop and lots. Mode: env ORB_QUICK_MODE = "paper" (default) | "signals" (log only) | "off".
"""
import os
from datetime import time

MODES = ("paper", "signals", "off")
MODE = os.getenv("ORB_QUICK_MODE", "paper").strip().lower()
if MODE not in MODES:
    MODE = "signals"  # an unknown value never places orders

SLUG = "orb-quick"
STRATEGY_NAME = ACCOUNT_NAME = "ORB Quick"
CAPITAL = 500000.0
SYMBOL = "NIFTY"
SESSION_OPEN = time(9, 15)

# the two trades: key -> name (the log's setup column)
TRADES = {"breakout": "Breakout", "reversal": "Reversal"}

BREAKOUT_BUFFER_POINTS = 5.0  # NIFTY spot points a close must clear the level by (breakout and reversal; ADR 0017)

DEFAULTS = {
    "orMinutes": 15,           # opening range 09:15 .. 09:15 + orMinutes - 1 (15: 09:15-09:29; 09:30 is the first signal)
    "breakoutBufferPts": BREAKOUT_BUFFER_POINTS,  # breakout: close >= OR high + this (CE) / <= OR low - this (PE);
                               # reversal after a stop: close back inside by at least this
    "targetPts": 20.0,         # premium target = entry price + this
    "stopPts": 10.0,           # premium stop = entry price - this
    "maxTrades": 2,            # 1: the breakout only; 2: + the reversal after its stop
    "strikeOffset": 1,         # strikes in the money from ATM (CE below, PE above): 1 = 1 ITM, 0 = ATM
    "lots": 4,                 # per trade, bought and sold together
    "dayLossStopPct": 2.0,     # no new entries once the day's loss reaches this % of CAPITAL
    "squareOff": "15:25",      # every open trade is sold then (this account's engine squares off then too, ADR 0013)
}

STALE_NO_ENTRY_SEC = 120  # no index tick for this long in market hours: no new entries (feed watchdog)
SUMMARY_AT = time(15, 35)
HEARTBEAT_MIN = 15


def merged(overrides=None):
    return {**DEFAULTS, **{k: v for k, v in (overrides or {}).items() if k in DEFAULTS}}


def hhmm(value):
    h, m = map(int, value.split(":"))
    return time(h, m)
