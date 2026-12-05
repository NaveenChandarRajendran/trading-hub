# ADR 0016: ORB Quick, a second ORB algo with premium exits

Date: 6-Dec-2026. Status: accepted.

## Context
Naveen wants a quicker opening-range algo next to the ORB Algo (docs/strategies/orb.md). It has a 15-minute OR, a break
on a 1-minute close, exits on the option premium (+20 / −10 checked on every tick), one reversal after a stop, 4 lots
and 1 ITM (docs/strategies/orb-quick.md). The ORB Algo's rules, config and results must not change.

## Decision
- **A separate algo, built from the ORB Algo's pieces.**
  - New: `orb_quick_config.py` (DEFAULTS, slug `orb-quick`, env `ORB_QUICK_MODE`), `orb_quick_logic.py` (pure rules),
    `orb_quick_service.py` (runner), `OrbQuickAdapter` in the Algos hub, and the page at `#/algos/orb-quick`.
  - Reused as they are: `algo_service.AlgoBroker` (its own paper account "ORB Quick", 15:25 square-off, ADR 0013),
    `candles.CandleBuilder`, the catch-up from Dhan's intraday history, `toi_algo_data.option_expiry`, the hub's log,
    trades, reports, settings and kill switch.
- **Shared without changing the ORB Algo.**
  - `orb_service.why_not` is the ORB liquidity rule moved to a module-level function; the ORB method delegates to it.
  - `orb_store.PgOrbStore(pg, prefix, summary_cols)`: the defaults are the ORB Algo's tables and columns. The prefix
    must be one of a fixed list (`orb_algo`, `orb_quick`) and is never taken from input.
  - ORB's tests pass unchanged, and a test pins its defaults.
- **Own tables:** `orb_quick_events`, `orb_quick_state`, `orb_quick_daily_summary` (one row per trade type, with
  premium points and spot points). Strategy "ORB Quick" (kind algo, naveen, ₹5,00,000) is created once at start, like
  the ORB Algo's.
- **Premium exits in the runner, not as engine orders.** On every Full packet of the open option, the runner feeds the
  paper engine's book, then checks LTP ≥ target or LTP ≤ stop. On a hit it sells all lots at market (the bid) at once.
  Keeping the rule in `orb_quick_logic.on_tick` keeps it pure and testable, and it gives the log its "Why". After a
  restart, the open trade is read back from `orb_quick_state` and checked again from the next tick on.
- **Paper only:** the modules import no Dhan order code. `test_orb_quick.py::test_cannot_reach_a_real_order_endpoint`
  checks the imports and order words, as the ORB Algo's test does.

## Consequences
- Two ORB algos run side by side on the same NIFTY feed. Each has its own account, P&L, reports and settings.
- Without live option ticks (feed down, token expired), the premium target and stop can't trigger. The 15:25
  square-off by the account's engine still runs.
- Decisions taken by default (listed in the spec, to confirm with Naveen):
  - a skipped or missed breakout ends the day;
  - a breakout closed by 15:25 or the kill switch arms no reversal.
