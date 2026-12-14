# ADR 0019: Trending OI Algo – Tight Exits: a second algo on a shared feed, with an exit profile

Date: 14-Dec-2026. Status: accepted (Naveen). Builds on ADR 0011 (Trending OI Algo) and ADR 0012 (Algos hub, shared
settings).

## Context
Naveen wants to test tighter exits on the Trending OI Algo's entries without changing the running algo: its behaviour,
settings, tables, account, P&L and reports must stay exactly as they are, and every existing test must pass unedited.
Both algos trade NIFTY on the same data, and Dhan's history and option-chain calls are rate limited.

## Decision
- **One rules module, two exit profiles.**
  - The tight exits live in `toi_algo_logic.py` as separate functions (`tight_tick`, `_ladder`, `size_lots`,
    `day_stop`, …).
  - They run only for trades opened under `s["exitProfile"] == "tight"` (stored on the trade as `o["profile"]`).
  - The classic settings have no `exitProfile` key, so the classic paths run exactly as before. The shared functions
    only gained branches that a classic trade never takes.
  - A golden test replays 2026-12-14 through the classic profile and compares the whole decision log with one recorded
    after the 15:15 square-off fix.
- **One service class, a config module.**
  - `ToiAlgoService(config=…)`: `trending_oi_algo_config` by default, `toi_tight_config` for Tight Exits.
  - The config gives the strategy / account name, capital, defaults, feed-owner key and mode env (`TOI_TIGHT_MODE`).
  - `exitProfile` is fixed in the config. It is not in DEFAULTS, the settings API refuses it, and it is not a
    Settings field.
- **Shared data, no extra Dhan load.**
  - Both services listen to the paper service's single Dhan feed. The tight one registers its keys under its own owner
    key (`toi_tight`); they are the same instruments, so the feed's subscription doesn't grow.
  - Both get one `ToiData`. Its Dhan history calls (index and future 1-minute candles at a start or restart) are
    memoised per minute and contract, so the second algo reuses the first one's answer.
  - The option chain, Trending OI rows and locked levels already come from the backend's caches.
  - Each service builds its own candles and indicators from identical inputs (cheap, in-process).
- **Storage: same layout, own prefix.**
  - `PgToiStore(prefix="toi_tight", slug="trending-oi-tight")` writes `toi_tight_events / _state / _candles /
    _daily_summary` (schema.sql), with settings in `th_algo_settings` under its slug. The prefix is whitelisted.
  - Restart recovery is the same code: the state JSON carries the new fields and the day / week halts.
- **Its own account:** "Trending OI Algo – Tight Exits" (₹5,00,000) via `ensure_algo_strategy`. The day stop (exit
  all) acts on this account's broker only.
- **UI and API:**
  - The routes are `/api/toi-tight/*`, the same module as the classic algo's, registered with a prefix.
  - Its status adds the stops, the nearest one, R, lots, the time-stop deadline and the day / week loss against the
    limits.
  - The Algos hub gets the `ToiTightAdapter` (with ladder cross-checks) and an Overview that reuses the Trending OI
    panel plus an "Exits & limits" card.
  - Telegram alerts cover it as a fifth algo.

## Consequences
- A third Trending OI variant would be one more config module, prefix, adapter and registry entry.
- Changing a shared logic function can still affect both profiles. The golden test (classic) and the 14-Dec scenario
  test (tight) catch it.
- The tight algo depends on the classic algo's entry rules: a change there changes both, which is intended (same
  entries).
- Two sets of Trending OI tables to look at, as with ADR 0011.
