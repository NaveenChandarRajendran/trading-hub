# ADR 0019: Trending OI Algo – Tight Exits: a second algo in its own modules, classic untouched

Date: 14-Dec-2026, revised the same day (Naveen's change of scope). Status: accepted. Builds on ADR 0011 (Trending OI
Algo) and ADR 0012 (Algos hub, shared settings).

## Context
Naveen wants to test tighter exits on the Trending OI Algo's entries.
- **Nothing may change for any other algo:** the classic Trending OI Algo, OI Breakout, ORB and ORB Quick keep their
  code, behaviour, settings, tables, accounts, P&L and reports exactly as they are.
- **The 15:15 square-off fix and the exit-error handling** found during this work apply to Tight Exits only.
- Both algos trade NIFTY on the same data, and Dhan's history and option-chain calls are rate limited.

A first version put the tight rules into the classic modules behind an "exit profile" switch, with one shared data
source. That changed code the classic algo runs, even where its behaviour stayed the same, so it was replaced by the
layout below.

## Decision
- **Separate modules for Tight Exits.** The classic files (`toi_algo_logic.py`, `toi_algo_service.py`,
  `toi_algo_store.py`, `toi_algo_api.py`, `algo_adapters.py`, `algo_service.py`, the `trending-oi` frontend) are
  byte-identical to naveen-dev before this work (`e4cb5ea`).
  - `toi_tight_logic.py`: imports the unchanged classic helpers (direction, filters, pullback, strikes, targets) and
    defines the tight `on_candle` (the classic entry plus the tight trade fields and the optional stop cap),
    `entry_gate` (plus the day / week halts), adds without averaging, no Supertrend trail, and the tight exits.
  - `toi_tight_service.py`: `ToiTightService`, a subclass of the classic `ToiAlgoService`. It overrides only what
    differs: its config and feed-owner key, every call into the rules, the exit path (the 15:15 square-off fix, the
    flat-account close, retries with one alert, the 15:16 check, P&L from the fills at a restart), risk sizing, and
    the day / week stops.
  - `toi_tight_store.py` (tables `toi_tight_*`, settings slug `trending-oi-tight`), `toi_tight_api.py`
    (`/api/toi-tight/*`), `toi_tight_adapter.py` (Algos hub: settings fields and ladder checks), `toi_tight_config.py`.
  - Frontend `src/algos/trending-oi-tight/`: its own Overview and API types.
- **`exitProfile` is config only:** it is set in `toi_tight_config`, refused by the settings API, and never a Settings
  field.
- **Market data:**
  - Tight listens to the paper service's single Dhan feed under its own owner key (`toi_tight`). The instruments are
    the same, so the subscription doesn't grow.
  - It has its own `ToiData` and makes its own Dhan history calls at a start or restart.
  - The classic algo keeps its own direct calls exactly as before; nothing is shared or cached between them.
- **Its own account:** "Trending OI Algo – Tight Exits" (₹5,00,000). The day stop exits this account's position only.
- **Additions outside the Tight modules, and only additions:**
  - `main.py`: the Tight block, the strategy card, the Algos hub entry, the Telegram list, the strategy at startup;
  - `schema.sql`: the `toi_tight_*` tables;
  - `frontend/src/algos/registry.ts`: one entry;
  - `algo_alerts.py`: one line that hooks a service's `alert_listeners`. Only Tight has that list, so the line does
    nothing for the other algos.
- **The classic golden test:** 14-Dec replayed through the classic algo must give the decision log recorded from a
  clean checkout of `e4cb5ea`.

## Consequences
- The 15:15 square-off issue in the classic algo (a trade left "open" in its state, so its Reports count it neither
  won nor lost) stays as it is until Naveen decides otherwise. The backfill script for it was removed.
- Changing the classic entry rules changes Tight's entries too, which is intended (same entries). But the tight
  `on_candle` and `_maybe_add` are copies: a change to those two classic functions must be copied over by hand. The
  14-Dec scenario test (Tight) and the golden test (classic) catch drift.
- Two sets of Trending OI tables to look at, as with ADR 0011.
