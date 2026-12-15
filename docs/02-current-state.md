# Current state

_Last updated: 2026-10-28 (users + login, step 1, on `feature/users-strategies`); before: 2026-10-23 (OI breakout algo on `feature/oi-breakout-algo`, built on `feature/sr-level-history`)_

## Apps (frontend, `src/apps/registry.ts`)
| App | Data | Notes |
|---|---|---|
| OI & OI Change (`option-strategy`) | pasted NSE option-chain-v3 JSON | Excel port; older styles (`index.css`) |
| Sensibull OI (`sensibull-oi`) | pasted Sensibull response | older styles |
| **Dashboard** (`dashboard`, landing page) | backend `/api/dashboard/*`, `/ws/paper` candles | top of the sidebar; design system |
| **Premium Analysis** (`premium-analysis`) | two pasted NSE option-chain-v3 JSONs | Manual group; design system |
| **PCR Trend Analysis** (`pcr-trend`) | pasted Sensibull OI + NSE option-chain-v3 JSONs | Manual group; design system; for Naveen's father, not on the Dashboard |
| **OI Support & Resistance** (`oi-support-resistance`) | pasted NSE option-chain-v3 JSON | new 2026-10-20; first app on the design system |
| **Paper Trading** (`paper-trade`) | backend `/api/paper/*`, `/ws/paper` (live Dhan feed) | simulation only; design system |
| **OI & OI Change Live** (`oi-change-live`) | backend `/api/option-chain` (Dhan) | paste app's formulas on live data; design system |
| **Sensibull OI Change Live** (`sensibull-oi-live`) | backend `/api/option-chain` (Dhan) | paste app's formulas on live data; design system |
| **OI Support & Resistance Live** (`oi-support-resistance-live`) | backend `/api/option-chain` (Dhan) | Refresh button only; each refresh = one snapshot |
| Trending OI (`trending-oi`) | backend `/api/trending-oi` | older styles; grid polish 2026-10-21 (see below) |
| Index Components (`components`) | backend `/api/quotes`, `/api/history` | own `--cp-*` palette |

## ORB Quick: 5-point breakout buffer — 8-Dec-2026 (`fix/orb-quick-breakout-buffer`, ADR 0017; merged 8-Dec)
After 7-Dec (NIFTY sitting on the OR level: a 1–3 pt close above it was bought and stopped, then the reversal too):
- breakout needs a close ≥ OR high + 5 (CE) / ≤ OR low − 5 (PE); a wick or a smaller close is logged and ignored;
- the reversal needs a close back inside by 5 (after CE: ≤ OR high − 5; after PE: ≥ OR low + 5);
- entry at the start of the next candle, as before. Setting `breakoutBufferPts` (default
  `BREAKOUT_BUFFER_POINTS` = 5) is editable in Settings and logged.
- Only ORB Quick changed (`orb_quick_config.py`, `orb_quick_logic.py`, its Settings field and page). 12 new tests in
  `test_orb_quick.py`.
- Merged into naveen-dev on 8-Dec (Naveen: "go with the new rule today").
- Replay: `backend/orb_quick_replay.py --day YYYY-MM-DD` (same rules, Dhan 1-minute history of NIFTY and the options;
  old rule = buffer 0 vs 5, side by side). Exits on 1-minute option highs / lows, so not tick-exact. Only days whose
  weekly expiry is still in the instrument list.

## ORB Quick algo — 6-Dec-2026 (`feat/orb-quick-algo`, ADR 0016, rules `docs/strategies/orb-quick.md`; merged into naveen-dev and live 6-Dec)
A second, separate ORB paper algo on NIFTY. The ORB Algo's rules, config and results are unchanged.
- Rules:
  - 15-min OR (09:15–09:29, locked by the 09:29 candle; 09:30 is the first signal candle);
  - first 1-min close above → buy CE, below → buy PE;
  - exits on the option premium, checked on every tick: target +20, stop −10;
  - target → done for the day;
  - after a stop, the first close back inside the OR → buy the opposite side once;
  - max 2 trades;
  - 1 ITM, 4 lots in one order each way, square-off at 15:25.
- Guards (as ORB): kill switch, 120 s feed watchdog, day loss 2 % of ₹5,00,000, liquidity (no strike fallback).
  Skipped or missed signals are logged and end that trade for the day.
- Restart: catch-up from Dhan's history. Missed signals are not traded; the open trade is read back from Postgres and
  its exits re-checked.
- Backend:
  - `orb_quick_config.py`, `orb_quick_logic.py` (pure), `orb_quick_service.py`;
  - `OrbQuickAdapter` in `algo_adapters.py`;
  - tables `orb_quick_events` / `_state` / `_daily_summary` (`schema.sql`, auto-created);
  - strategy and account "ORB Quick" (kind algo, naveen, ₹5,00,000) created at start;
  - env `ORB_QUICK_MODE` = paper (default) | signals | off; Postgres only.
  - Shared from ORB without changing it: `orb_service.why_not` (liquidity), and `orb_store.PgOrbStore(prefix=...)`.
- Frontend:
  - the page `#/algos/orb-quick` (hub registry entry);
  - Overview: OR, the two trades with their "Why", the open trade with premium, target, stop, best and P&L, and
    today's closed trades;
  - Log, Trades, Reports (by trade type), Settings and the kill switch are the hub's shared tabs.
- Tests:
  - `test_orb_quick.py` (21: rules, runner on the paper engine, restart, guards, records, paper-only guard);
  - `test_orb_quick_db.py` (Postgres);
  - `algos/orb-quick/Overview.test.tsx`.
- Limits:
  - without live option ticks the premium target and stop can't trigger (15:25 still squares off);
  - confirmed by Naveen (6-Dec): a skipped or missed breakout ends the day; a breakout closed by 15:25 or the kill
    switch arms no reversal.

## Growth Plan redesign — 13-Nov-2026 (`feature/growth-plan-ux`, not merged yet)
Plans home with cards (status, this month, sparkline, +N linked strategies, Show archived), right-side new / edit
drawer with a live preview, plan detail (tiles, plan vs actual chart, month grid, projection, ⋯ menu with Delete
confirmation). Status rule: On track within ± half a month's target (per-user factor, th_user_prefs). Backend: plan
settings + unarchive. Details: docs/features/growth-plan.md "Redesign".

## Growth Plan + Plan Tracker (branch `feature/growth-plan`, `docs/features/growth-plan.md`, ADR 0009)
Built 28-Oct-2026. Planner page (sidebar, under Strategies): compounded / simple monthly target, year + month tables,
+5 years up to 20, CopyValue, CSV, saved plans per user (`th_growth_plans`). Apply a plan to a strategy (one active per
strategy, history kept: `th_strategy_plans`). Strategy view frame (`#/strategies/<id>`, cards link to it) with the Plan
tab: 12 month boxes per plan year (met / below / loss / flat / future, current outlined), hover with catch-up figures,
year summary (plan vs actual, ahead / on track / behind, needed % per month). Strip on Paper Trading and Power Scalper.
Capital changes are cash flows (`th_capital_events`). Tests: `growth-plan/logic/*.test.ts`, `test_growth_plans.py`.

## Users and login (branch `feature/users-strategies`, ADR 0008, `docs/users-and-strategies.md`)
Step 1 of 6 done (28-Oct-2026), not merged yet. The backend serves the UI at **http://127.0.0.1:8000**; everything is
behind a login (default deny in `auth.AuthMiddleware`: 401 `{"login": true}` / WebSocket 4401; open: login + the UI
page). Users only via `backend/scripts/create_user.py`; argon2id; 30-day sliding sessions (HttpOnly, SameSite=Lax);
5 failed logins / 15 min per username and per IP. Frontend: `src/shared/auth/` (AuthGate, login page, top-bar user +
Log out), relative API calls (`shared/api.ts` `apiFetch`, `wsUrl`), Vite proxy for `/api` and `/ws`. Double-clicked
`dist/index.html` only shows how to start. Tables `th_users`, `th_sessions`, `th_login_attempts`. Tests:
`backend/test_auth.py` (every route 401 / 4401, limits, expiry, logout, Postgres store, CLI), `shared/auth/auth.test.ts`,
feed 4401 test.
Step 2 done (28-Oct): `th_strategies` (+ `th_user_prefs`, `pt_daily_summary`, `strategy_id` on pt_accounts / pt_orders /
pt_trades / pt_positions / pt_order_levels / scalper_daily_summary / algo_events / algo_state / algo_daily_summary;
writes fill it from the account), `strategies.py` + `/api/strategies*` (owner-only, 404 for others; set / reset
capital, archive need a flat book), `scripts/migrate_users_strategies.py` (backup, one transaction, idempotent,
P&L check; rehearsed on a copy of the live tables, NOT run on the live DB yet). Tests: `test_strategies.py` (rules +
isolation, JSON and Postgres), `test_migration.py`. Steps 3-4 done (28-Oct): one paper engine per strategy shared by Paper Trading and Power Scalper, owner-only
WebSocket events, algo pages only for naveen, "Trading into" selector in both tools, basic Strategies page (cards,
create, archive). Fresh start instead of a data migration (`strategies.bootstrap`; old trade data deleted 27-Oct after
a backup). Next: strategy view (tabs, notes, edit, reset, exit all) and Compare.

## Dashboard (branch `feature/dashboard`, ADR 0003)
Landing page (`/`), at the top of the sidebar above Manual / Live. Run the backend (`python main.py`) and open it.
- Chart: TradingView Lightweight Charts `5.2.1` (exact pin, attribution logo + link kept). Candles from
  `GET /api/dashboard/candles?symbol=&interval=1|3|5|15` (Dhan `/charts/intraday` 1-minute, today + previous trading
  day, cached 60 s open / 15 min closed, aggregated to 09:15-aligned IST buckets in `backend/candles.py`). The live
  1-minute candle comes as `{"type":"candle"}` on `/ws/paper` (paper feed's single Dhan connection, built from index
  ticks by IST receive time). Colours read from the tokens and follow the theme without a reload.
- S1–S3 / R1–R3: the backend's recorded levels (stability rule, see "S/R level history" below), drawn as step
  segments over the time each was in effect. Before anything is recorded today, the raw `topLevels` ranking of the
  summary's chain is drawn across the bars (and said so under the chart). Levels row with CopyValue + "Copy levels for
  chart". Chart: 560px (480px on short screens).
- `GET /api/dashboard/summary?symbol=&expiry=&stocks=` (`backend/dashboard_api.py`): the cached chain, newest Trending
  OI rows and component quotes + daily candles (previous closes warm up in a background thread → `warming`), each
  section with its own status (ok / stale / warming / empty / token / error). Auto-refresh 1 min (Settings: 30 s–5 min).
- Glance cards (`logic/cards.ts`), each with the app's own logic: Trending OI (latest sentiment), OI & OI Change
  (final average vs spot), Sensibull (anticipated vs spot; Change in OI, 10 + 20, ±25), Index Components (index move
  from components, ±0.05 neutral band; no verdict while previous closes load), OI S&R (spot vs S1 / R1, "Levels" tag,
  no verdict). Consensus line counts verdicts only. Below 1200px the cards go under the chart.
- Indicators (toggles in the chart header, remembered per browser; Volume and RSI on by default):
  - RSI 14 (Wilder, = TradingView ta.rsi) in its own pane, 0-100 with dashed 80 / 20 lines.
  - EMA 20 (= ta.ema, SMA seed) on the candles.
  - Volume = the near-month index future's (NIFTY / BANKNIFTY OCT FUT ...; `instruments.near_future`, rolls the day
    after expiry; stored apart from the options in `option_instruments.json`). Dhan does send volume for the index
    itself (~293 M on 21-Oct, most likely constituent shares; last minutes stuck at one value), so the future's
    contracts are used instead, as TradingView's NIFTY1!. History merged per minute in `/api/dashboard/candles`;
    live minute from the feed's running day volume (`VolumeBuilder`, `"volume"` messages on `/ws/paper`).
  - The page keeps 1-minute candles and groups them per interval itself (`logic/candles.ts aggregate`, same 09:15
    buckets as `backend/candles.py`), so switching interval needs no request and live volume is never double counted.
- Dhan's intraday toDate is exclusive by date: the candles request runs to the day after the last session
  (before this, today's candles were missing from the history during market hours).
- Tests: `backend/test_dashboard_api.py`, `backend/test_candles.py`, `backend/test_instruments.py`,
  `src/apps/dashboard/logic/*.test.ts` (RSI checked by hand on the StockCharts closes: 70.46, 66.25).
- Known limits: the live candle is untested against real ticks (built after market hours; check at 09:15). Dhan's
  intraday data has no 09:15 candle for the index (first is 09:16), so the first bar of the day comes from the live
  feed. Trending OI is empty after midnight until the first snapshot (the tracker starts fresh each day).
  Backend refactor: `/api/quotes`, `/api/history` and `/api/trending-oi` bodies moved into shared helpers in `main.py`.

## Trade Recap — 15-Dec-2026 (ADR 0020; merged into naveen-dev b990065, live from the 15:52 restart on 15-Dec; recording from 16-Dec 09:15; MOCK mode removed)
- **What it is:** Trading → Trade Recap. For a day and a paper account: the P&L curve 09:15–15:30 IST (one point a
  minute) with peak, low (with times), gave back (peak − final), won / lost, the trades as markers (▲ entry / add,
  ● partial, ▼ exit) and a trades table (CSV). Other accounts can be overlaid. Today updates live once a minute at
  hh:mm:05; past days work from the recorder's first day (no backfill). PNG download of the chart.
- **Backend:**
  - `pnl_recorder.py`: read-only, hh:mm:03 each trading minute; one engine lock at a time with a 200 ms try (busy =
    a gap); one batched insert a minute on its own 2-connection pool.
  - `recap.py` (maths), `recap_api.py` (`/api/recap/accounts`, `/api/recap?day&accounts`, owner only).
  - Tables `th_pnl_minute`, `th_recap_contract`. `main.py`: additions only (`recap_db`).
- **Frontend:** `src/apps/trade-recap/` (TradeRecapApp, RecapChart on lightweight-charts, logic + tests).
- **Open it:** http://127.0.0.1:8000/#/trade-recap (`?day=2026-12-16&accounts=12,17` or `&strategy=<name>`).
- **Tests:** `test_recap.py` (11: the 14-Dec trade's curve, peak / low / gave back, gaps, markers, the recorder's lock
  rules with a fake engine and a real paper engine, the API with a fake store, create_app wiring) and
  `logic/recap.test.ts`.
- **Limits:** v1 leaves out Strategy Builder's options strategies; a manual account appears on a day only once it
  is used that day; a busy engine lock (> 200 ms) or a backend restart leaves gaps.

## Trending OI Algo – Tight Exits — 14-Dec-2026 (`feature/toi-tight-exits`, ADR 0019)
- **What it is:** a second paper algo with the Trending OI Algo's entries and new exits (rules:
  `docs/strategies/trending-oi-algo-tight.md`).
  - Exits: premium stop −25 % (0 = off), risk sizing (₹5,000 per trade; optionally skip instead of size down), an
    optional index-stop cap `maxStopPts`, no averaging, a profit-lock ladder, half out at 1R or the first level, the
    rest at the second level or 2.5R, a premium trail of −20 %, a 45-minute time stop (0 = off).
  - Limits: a day stop at −₹6,000 (exits all), a week stop at −₹10,000, half risk after +₹8,000.
  - Its own strategy and account "Trending OI Algo – Tight Exits" (₹5,00,000), tables `toi_tight_*`, settings slug
    `trending-oi-tight`, env `TOI_TIGHT_MODE` (paper by default).
- **Scope rule (Naveen, 14-Dec):** nothing changes for any other algo. The classic Trending OI, OI Breakout, ORB and
  ORB Quick files are byte-identical to `e4cb5ea`.
  - Tight lives in `toi_tight_logic.py`, `toi_tight_service.py` (a subclass of the classic service),
    `toi_tight_store.py`, `toi_tight_api.py`, `toi_tight_adapter.py`, `toi_tight_config.py` and the frontend
    `src/algos/trending-oi-tight/`.
  - Outside those, there are only additions: `main.py` wiring, the `schema.sql` tables, one registry entry, and one
    `algo_alerts.py` line.
- **The 15:15 square-off fix** (an exit at / after the engine's square-off, closing from a flat account, retries with
  one alert, the 15:16 check, P&L from the fills at a restart) is in Tight only.
  - In the classic algo the bug stays: on 26-Nov, 30-Nov, 10-Dec and 11-Dec its trade stayed "open" in
    `toi_algo_state`, so its Reports count those days 0 won / 0 lost.
  - No backfill.
- **Tests:**
  - `test_toi_golden.py`: the classic 14-Dec decision log equals the one from a clean `e4cb5ea` checkout.
  - `test_toi_tight.py`, `test_toi_tight_exit_fix.py`, `test_toi_tight_db.py` (Postgres).
- **Research (read-only):** `docs/research/toi-tight-replay-2026-11-12_to_2026-12-14.md` (classic vs tight vs v3 risk
  caps, MAE / MFE); `scripts/fetch_toi_research.py`, `scripts/toi_research.py`, `toi_algo_replay.py`.
- **See it:** Algos → "Trending OI – Tight Exits".

## Telegram: algo alerts + one day summary — 12-Dec-2026 (`feature/telegram-algo-alerts`, ADR 0018)
- What the bot sends on its own now:
  - the entry and exit of every paper algo (ORB Quick, ORB Algo, Trending OI Algo, OI Breakout Algo), plus Trending
    OI's adds and partial exits;
  - the Dhan-token warning;
  - **one day summary at 15:31**: the total, each algo with its trades and reasons, the manual Telegram strategy (bot
    and app trades), and the month-to-date net.
- Manual trades no longer get automatic SL / target / 15:20 messages; they show in the summary. Replies to `/entry`,
  `/exit`, `/exitall`, `/pnl` and `/trades` are unchanged.
- How it works:
  - `AlgoBroker.listeners` fires on each FILLED order;
  - `backend/algo_alerts.py` formats the live messages (sent 2 s after the fill) and builds the summary from the paper
    store (`trades_between` / `orders` / `day_summary`, the same records as the P&L diary);
  - `main.create_app` passes the four algos to the `Desk`.
- Exit reasons:
  - ORB and ORB Quick exit orders are tagged `"... exit: <reason>"` (a label only; rules unchanged);
  - Trending OI tags already carry the reason; an engine square-off reads "Auto square-off HH:MM";
  - the OI Breakout's reason comes from its closed trade.
- Tests: `test_algo_alerts.py` (9: the hook on the real engine, entry / add / partial / exit / square-off texts, the
  summary over the store, signals / off, a failing listener). `test_telegram.py` is updated: automatic exits are
  silent, and the new summary is checked.
- Limits: an algo in signals mode sends no live messages; nothing is sent while the backend is down; a restart after
  15:45 skips that day's summary.

## Telegram paper-trading bot — 1-Dec-2026 (`feature/telegram-paper-trading`, ADR 0015; live since 1-Dec)
PAPER ONLY: trade from the phone into a manual strategy "Telegram" through the existing paper engine. It never places
real orders: no Dhan order endpoint exists, and a guard test keeps the bot modules away from the Dhan client and HTTP
libraries.
- Commands:
  - `/entry <NIFTY|BANKNIFTY> <CE|PE> <ATM|ATM±n|strike> [sl pts] [tgt pts] [lots n]` (defaults sl 20, tgt 40,
    1 lot; nearest expiry; ATM = strike nearest spot; ATM+1 = one listed strike higher). It sends a preview with
    LTP / bid / ask, qty, SL and target, plus [Confirm] [Cancel] buttons (60 s).
  - `/exit [n]`, `/exitall`, `/pnl`, `/trades`, `/help`.
- Fills:
  - entry is a market BUY at the best ask;
  - SL and target trigger on LTP and sell at the bid (target-on-LTP is a new opt-in engine rule, for this strategy
    only);
  - `/exit`, `/exitall` and EOD sell at the bid.
- Rules: entries 09:15–15:20 on trading days, square-off 15:20, one open trade per contract.
- Messages: exits show entry → exit, gross, charges and net. There's a 15:31 day summary and a one-time Dhan token
  expiry alert. (Since 12-Dec, ADR 0018: only exits asked for with `/exit` / `/exitall` get a message, and the
  summary covers every algo too.)
- Files:
  - `backend/paper_trading.py` (pure: parsing, strikes, levels, texts);
  - `telegram_desk.py` (commands against `PaperService`; fills → messages);
  - `telegram_bot.py` (python-telegram-bot, long polling, allowed chat only, own thread);
  - `PaperService.set_rules` and `PaperEngine(target_on_ltp)`;
  - `main.telegram_config()`, and `create_app(telegram=...)` starts and stops the bot in the lifespan.
- Tests: `test_telegram.py` (34 tests: parsing, the fixture chain, SL / target / EOD through the real engine, restart,
  alerts, chat filter, paper-only guard).
- Run: set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID` (and optionally `TELEGRAM_USER`) in
  `backend/.env.local` (see `backend/.env.example`), `pip install -r requirements.txt`, then `python main.py`.
  Without a token, the backend runs as before.
- Limits: nothing is watched while the backend is down; without live ticks SL / target can't trigger; NIFTY and
  BANKNIFTY only, option buying only.

## Strategy P&L diary — 1-Dec-2026 (`feature/strategy-pnl`; merged into naveen-dev and live 1-Dec)
Dhan-style Traders Diary per strategy: the **P&L tab** on a strategy page (`#/strategies/<id>/pnl`, also a "P&L" button
on each card) and the **P&L diary** of all strategies (`#/strategies/all/pnl`, button on the Strategies home).
- Views Weekly (Mon–Sun) / Monthly / Yearly (financial year Apr–Mar). Snapshot: net realised P&L, most profitable
  day in the period and of all time, trading days (weekdays not NSE holidays, up to today), traded on, in-profit
  days, longest winning streak, current streak (+wins / −losses ending on the latest traded day).
- Monthly: four month calendars at a time (Apr–Jul, Aug–Nov, Dec–Mar as on Dhan), day boxes shaded by net in four
  steps of the biggest day of that month, month totals, "profitable days x/y". Weekly: seven day tiles. Yearly:
  twelve month tiles (click opens the month). Click a day to filter the summary and trades to it.
- Summary: overall (gross) P&L, net P&L, total trades, charges, brokerage. Trades: list or grid of day cards.
- **Realised only.** Manual / algo: day gross = `day_summary` realised, charges and brokerage from the fills,
  trades = closed round trips (open ones listed, greyed). Options: realised booked by each `op_fills` row, trades =
  fills that booked P&L. Net = gross − charges. All capital periods (pt_accounts) of a strategy are added up.
- Backend `strategy_pnl.py` (pure) + `GET /api/strategies/{id|all}/pnl` (all days) and
  `/pnl/trades?from=&to=` (≤ 400 days) in `paper_api.py`; owner only (404). Frontend `apps/strategies/PnlDiary.tsx`,
  maths `logic/diary.ts` (tests). Needs a backend restart once merged.
- Limits: no CSV export yet; the diary reads every fill of a strategy on each load (fine at paper-trading volumes).

## Strategy Builder: create-a-strategy UX — 13-Nov-2026 (`feature/builder-ux`, ADR 0014; not merged yet)
Start screen (template / option chain / draft or portfolio), template gallery with thumbnails and tags, guided flow
Choose → Adjust → Review with checks A–F (+G) and GO / SKIP, Naveen's rules (IC A 95 %, IC B 90 %, IC Monthly Delta),
"Save as weekly rule" (th_builder_rules, /api/builder/rules), check thresholds per user (/api/builder/checks), sticky
summary bar, warning chips, docked chain, "Trading into:". Radix primitives in shared/ui/radix.tsx. Details in
docs/features/strategy-builder.md. No change to the maths, pricing, margin or paper engine.

## Strategy Builder (spec `docs/features/strategy-builder.md`) — live from 28-Oct-2026
Split A (Builder) / B (options paper engine: short legs, margin, overnight, expiry) / C (Strategy Lab weekly rules).
Step 1 of A done (28-Oct): maths library `src/apps/strategy-builder/logic/` — Black–Scholes + Greeks + implied vol,
expiry payoff / breakevens / max profit-loss with "unlimited", T+0 value, position Greeks, lognormal POP; 25 tests incl.
the 3 Nov iron condor checked against Dhan. Step 2 done: Live → Strategy Builder page (legs table, templates around
ATM, live mid prices + IV, tabs). Step 3 done: SVG payoff chart (expiry + target-date curves, breakevens, weekly
bands, zoom / pan, what-if sliders), summary (POP, reward : risk, charges) and Greeks. `/api/paper/chain` now also
returns `chargeRates`. Option chain for picking legs. Step 4 done: Dhan basket margin, drafts per user
(`th_builder_drafts`), Analyze positions. Needs a backend restart once merged (new routes + table). Not merged.

## Options paper trading (ADR 0010, spec `docs/features/options-paper.md`) — live from 28-Oct-2026
Part B of the Strategy Builder: an `options` strategy kind with short legs, overnight positions and expiry settlement
(15:30 spot; STT on ITM longs; Dhan basket margin, refused without it). Step 1 done (28-Oct): pure engine
`backend/options_engine.py` + 10 tests. Step 2 done: service, routes, settlement timer, options kind, records in the
report tables (585 backend tests incl. Postgres). Step 3 done: Builder "Paper trade" dialog + "Paper positions" panel. Step 4 done: Options kind on the Strategies page,
reports checked end to end. Merged into naveen-dev with the Strategy Builder; backend restarted 28-Oct 22:30.
Portfolios report (29-Oct, `feature/options-report`): Strategy Builder → Portfolios shows each options strategy's
Total / Booked / Unbooked, month by month (by expiry month) and trade by trade (`options_report.py`,
`GET /api/options/report|portfolios`). Needs a backend restart after market hours to go live.

## Trade Window (spec `docs/features/trade-window.md`) — built 29-Oct-2026 (`feature/trade-window`)
Chart-free 1Cliq-style order window, PAPER ONLY, buy only, same "Trading into" strategy as Power Scalper. Orders can
carry SL / target points (OCO on fill) and market protection %; Cancel all; a day MTM limit per strategy
(`backend/mtm_limit.py`: cancel + sell everything, no new buys that day). Needs a backend restart to go live.

## SENSEX in the Strategy Builder — 29-Oct-2026 (`feature/sensex`)
SENSEX (BSE) options in the Builder and its options paper trading (chain, margin, Paper trade, settlement, Portfolios);
not in the other trading screens. Details in `docs/features/strategy-builder.md` → SENSEX.

## Untraded strikes — 29-Oct-2026 (`feature/sensex-support`)
Strikes with no OI and no trade today never show or use Dhan's base price: hidden / "No trades" on the chains, "No
market" on Builder legs (numbers and Paper trade blocked), templates move outward. Details in
`docs/features/strategy-builder.md` → Untraded strikes.
30-Oct: option-chain LTP is now the last trade only (`backend/last_trades.py`: Dhan's chain sends the previous close
for legs with no trade today); "no trades today" strikes are greyed and no market. → LTP = the last trade only.

## Algos hub — 12-Nov-2026 (`feature/algos-hub`, ADR 0012; not merged yet)
Sidebar sections: Trading, Analysis (Live), Analysis (Manual), Planning; one **Algos** entry (Intraday / Positional).
`#/algos` home: a card per algo (status, today's / MTD P&L, open position, last event). `#/algos/:slug/:tab`: shared
header (status, P&L, kill switch) + tabs Overview (the algo's own panel) and the shared Rules / Log / Trades / Reports /
Settings. Old `#/algo`, `#/trending-oi-algo` redirect. Positional: empty state, "+ New positional algo" disabled.
- Frontend: everything in `src/algos/` (registry.ts, routes.ts, AlgosApp.tsx, AlgoTabs.tsx, api.ts, logic/hub.ts;
  per algo `oi-breakout/` and `trending-oi/` with Overview.tsx + logic). Rules: `marked` 12.0.2 (pinned), raw HTML escaped.
- Backend: `algos_api.py` (/api/algos/*, owner-only) over `algo_adapters.py` (OiBreakoutAdapter, ToiAdapter).
- Settings of every algo: `algo_settings.py`, tables `th_algo_settings` + `th_algo_settings_log` (old -> new, time, user);
  defaults stay in algo_config.py / trending_oi_algo_config.py. Both algos' settings are editable; changes apply to new
  decisions, open trades keep their stop / target % and lots. `toi_algo_settings` is no longer used.
- ORB Algo (built 12-Nov, not merged yet): rules docs/strategies/orb.md; backend orb_config.py, orb_logic.py (pure rules
  + replay_day), orb_service.py (runner, own "ORB Algo" account, 15:25 square-off, ADR 0013), orb_store.py
  (orb_algo_events / _state / _daily_summary; settings slug "orb"); wired in main.py (env ORB_ALGO_MODE, default paper;
  the strategy is created at startup). Hub: OrbAdapter, `GET /api/algos/orb/overview`, Reports "By setup".
  Frontend: src/algos/orb/ (Overview: the three ORs, setup states, open positions).
- ORB replay: `python orb_replay.py` (read-only Dhan 1-minute history, cached in data/orb_history/; Dhan's goes back to
  Apr 2017) -> docs/strategies/orb-replay.md. Over the video's period the results are close to the video's numbers.
  Note: Dhan's /charts/intraday drops the first day's 09:15 candle when fromDate is 09:15:00: ask from 09:00.

## Trending OI Algo — 12-Nov-2026 (`feature/trending-oi-algo`, ADR 0011)
Second paper algo on NIFTY: Trending OI direction, pullback to Supertrend(10,3) / futures VWAP, 1-ITM options, adds
(averaging / pyramiding with a risk guard), partial exits at the locked OI levels, breakeven, Supertrend trail.
Rules: docs/strategies/trending-oi-algo.md; numbers: backend/trending_oi_algo_config.py (+ the page's Settings).
Backend: toi_algo_logic.py (rules), indicators.py, toi_algo_data.py, toi_algo_service.py (runner), toi_algo_store.py
(own toi_algo_* tables), toi_algo_api.py (/api/toi-algo/*). Page: Live -> Trending OI Algo. Env TOI_ALGO_MODE.

## Power Scalper (branch `feature/scalper`, spec `docs/features/scalper.md`, ADR 0007)
PAPER ONLY, phase 1 built (steps 1-5, 27-Oct-2026); step 4 TP / SL drag still needs a market-hours check; phase 2 (Option Chain, Depth, OI Insights tabs) not started. Backend: a third paper account "Scalper" (`scalper_service.py`,
own engine, `source='scalper'`, default capital ₹1,00,000), `/api/scalper/*` (`scalper_api.py`), reports from fills
(`scalper_reports.py`: round trips, day rows, tiles), `scalper_daily_summary` at 15:35 IST. OCO target / stop in
`paper_engine.set_protection` (`pt_orders.oco_group`; fixes "target rejected after a stop"). P&L calendar account
filter: Manual / Algo / Scalper / All (`/api/paper/pnl|trades?account=`). Tests: `test_paper_oco.py`,
`test_scalper.py` (incl. Manual / Algo unchanged), `test_paper_store.py` (Postgres).
Step 2 done: page Live → Power Scalper (`src/apps/scalper/`): `/ws/scalper` live ticks / candles / volume, option
history `/api/scalper/candles`, index + ATM CE / PE charts on one synced time grid (volume pane), Trade panel
(tickets: step 3), Positions / Orders strip, Reports view. Candle helpers moved to `src/shared/chart/candles.ts`.
Tests: `scalper/logic/*.test.ts`.
Layout fixes (28-Oct, `fix/scalper-ui`): the Positions / Orders strip is collapsed to its header on every load (charts get
the full height); ▲ or a Positions / Orders / Open / Closed tab opens it, ▼ hides it, its top edge drags to resize
(120 px to 60 % of the window, height remembered in this browser as `scalper.stripHeight`). The strike dropdown is drawn
on `document.body` at a fixed position (kept on screen, opens upward when there is no room below), so the Trade panel
never scrolls sideways. Pure helpers + tests: `scalper/logic/layout.ts`.
TP / SL display fix (28-Oct, live market): setting a target / stop placed the OCO orders but the page never got the
updated position, so no TP / SL lines and empty Target / Stop columns. The page now applies the position the PUT returns
(live on refresh, 28-Oct); `paper_api._publish` re-sends a position when its orders change without a position event
(live after the next backend restart).
Ticket "Need ₹…" (28-Oct): next to Lots / Qty, ask × qty for the chosen lots (charges extra), red when above the
available funds (`checkTicket` `cost` / `short`).
Big chart + drawings (28-Oct, `feature/scalper-drawings`): every chart head (`ChartPanel.tsx`) has drawing tools and ⤢
maximise. Maximised = the same chart large in an overlay (✕ / Esc / click outside closes; TP / SL drag works there too).
Tools: select, trendline (two clicks or press-drag), rectangle zone, horizontal line (one click, price on the axis);
drag a drawing or its ends / corners, Delete removes the selected one, Esc cancels / deselects, 🗑 clears the chart.
Drawings are pinned to time + price (`logic/drawings.ts`: bar-index interpolation, so they hold across 1m / 3m / 5m and
gaps), drawn as an SVG over the price pane (`DrawingLayer.tsx`), saved in this browser only (`localStorage`
`scalper.drawings.v1`, per index / per option security id; an option's drawings are dropped after its expiry).
Limits: not on other PCs / browsers (no backend save), one colour, no extended (ray) lines.
Chart gap fix (28-Oct): the minute-by-minute history refresh (Dhan intraday, newest minutes still forming, backend cache
up to 60 s) replaced complete live minutes with stale copies, so the bar before a bucket boundary stayed cut (a gap to
the next bar; seen at 13:00, NIFTY really closed 12:59 at 22,761). `withHistory` now keeps the live close of minutes
the feed built (history adds open / wider high-low / missed minutes). The Dashboard loads history once: not affected.
TP / SL near the entry (28-Oct): the "drop on the position label = cancel" zone was a full-width ±12 px band around the
entry line, so a stop dropped just below the entry was ignored (new) or cancelled (existing). Now only the label's own
box (+6 px) cancels (`logic/drag.ts` `onBox`).
TP / SL labels (28-Oct): the price-line titles were drawn under the TP / SL grips and got covered; the grips now carry the
whole text ("TP 204.90 · +1,034.80 ⋮", P&L in Indian grouping) and the lines have no title.
Partial exits + trailing SL (28-Oct, `feature/scalper-partial-trail`, rules in `docs/features/scalper.md`): 25 / 50 / 75 %
exits (round down, ≥ 1 lot) and a points-based trailing stop run by the paper engine (`paper_engine.exit_partial` /
`set_trail` / `_trail`, `pt_orders.trail_*`), routes `POST /api/scalper/exit/{id} {pct}`, `PUT /api/scalper/trail/{id}`;
UI on the chart label and Positions rows (`TrailControl.tsx`, `logic/exitPlan.ts`). Tests: `test_paper_trail.py`,
`test_scalper.py`, `test_paper_store.py`, `exitPlan.test.ts`. Needs a backend restart; the buttons only show when the
backend sends `trail` on positions (an old backend ignores `pct` and would sell everything).
TP / SL zones (28-Oct): TradingView-style green (entry → target) and red (stop → entry) bands on option charts, from the
opening buy's candle (`logic/zones.ts` `openingTime`) to the right edge; a stop above the entry (trailed) shows as a
stronger green "locked" band; a dragged line moves its zone live. Drawn behind the candles: the Scalper chart background
is now transparent and the zones sit in `.sc-zones` under the canvas (portal from `PositionOverlay.tsx`).
TP / SL grips moved to the left edge (28-Oct): at the right (by the price axis) their text covered the newest candles; a
grip level with the position label sits just right of it.
Compact position label on the small charts (28-Oct): price pane < 720 px → label "390 −1,389 INR ⋯" opens its buttons on
hover / focus; grips show "TP 217.75" (full P&L in the tooltip and in the maximised view); grips placed side by side
when level with the label or each other (`logic/drag.ts` `placeGrips`).
Strategy view header (28-Oct): "← All strategies" link on top, name (xl) + kind pill, description below; Total / Unbooked /
Booked / Capital as label-over-value on the right. Links inside empty states use the accent colour (`ui.css`).

## OI breakout algo (branch `feature/oi-breakout-algo`, ADR 0005, rules `docs/strategies/oi-breakout.md`)
PAPER ONLY. Runs inside the backend all day for NIFTY and BANKNIFTY: levels locked at 09:30, breakout-pullback and range
setups on 5-minute candles, filters from the live apps, its own "Algo" paper account (₹1,00,000). `ALGO_MODE` =
`paper` (default) / `signals` / `off`. Page: Live → Algo (paper).
- Backend: `algo_config.py` (all numbers), `algo_logic.py` (pure rules), `algo_filters.py` (Python ports of the
  OI & OI Change, Index Components and RSI functions, golden-tested), `algo_service.py` (runner, own PaperEngine,
  decision log, restore), `algo_api.py` (`/api/algo/status`, `/events`, `/stop`, `/stop-exit-all`, `/resume`).
  `paper_api.py`: packet listeners + extra feed subscriptions. Store: `pt_accounts.name`, `pt_orders.source/setup`,
  `algo_events`, `algo_state` (JSON: in `paper.json`, now written under a lock). Log file `backend/logs/algo-<day>.log`.
- Frontend `src/apps/algo/`: status per index (levels, setup, open trade), kill switches, today's trades with
  "Why" (entry and exit reasons) and "Copy review", decision log (filters, date).
- Tests: `test_algo_logic.py` (state machine), `test_algo_filters.py` (ports vs TypeScript), `test_algo_service.py`
  (end to end with the real engine: entry, exits, 15:15, risk, stale data, restart, kill switch, signals mode, the
  no-real-orders check), `algo/logic/algo.test.ts`.
- First live paper day 23-Oct-2026 (A): ran all day, no trades (see "23-Oct review" below).
- Feed reconnect storm fix (27-Oct, `fix/feed-reconnect`): feed only 09:00–15:35 IST on trading days and with a valid
  token, short-lived connections (< 10 s) keep the backoff growing, HTTP 429 → 60 s doubling to 5 min, repeated feed
  lines collapsed per 5 min, token check (`DhanClient.check_token`, GET /profile) at algo start and 09:00.
  Tests: `test_dhan_feed.py`, `test_dhan_token.py`, `test_algo_health.py`.
- Broken levels and setup priority (27-Oct, `fix/broken-levels`, every variant): level state per index per day
  (`state["broken"]`: a support closed below by the buffer / a resistance closed above is broken until a close back
  beyond it by the buffer); no Range CE at a broken S1, no Range PE at a broken R1; max 1 range trade per level per day
  (`state["rangeTaken"]`); each open trade records its level and D never arms the other side at that level; a retest
  that closes on the wrong side of an armed level is logged. New log kind `level` (type `levels`).
  A break on the candle that stops the open trade still arms its setup (`ARM_ON_STOP_CANDLE`, on since 27-Oct).
  Replay-only options in `algo_config.py`, off (Naveen, 27-Oct): `STOP_BUFFER`, `RANGE_TOI_WITH_MIN`.
  `algo_replay.py --rules before-27oct,live,stop50,range-toi20` compares them; `--export-scenario` writes
  `fixtures/scenarios/<day>.json`.
  Tests: `test_algo_levels.py` (rules), `test_algo_scenarios.py` (23 / 26 / 27-Oct as stored, one-setup-per-level
  check on every candle of every day, variant and rule set). The 27-Oct fixture was exported at 11:55 (partial day).
- Reliability (24-Oct): feed watchdog in `dhan_feed.py` (polled recv, reconnect after 2 min without packets in market
  hours, `on_event` into the algo log), per-index watchdog + logged resubscribe / reconnect attempts, exceptions with
  tracebacks, heartbeat every 15 min, status `health` (ok / stale / error + reason) on the page, network calls outside
  the algo lock, candles only 09:15–15:30 and opening at or after 09:30. Tests: `test_algo_health.py`,
  `test_dhan_feed.py`.
- Risk rules from 26-Oct-2026 (`algo_config.py`): premium stop −10 %, premium target +20 % (or the level target zone,
  whichever first), max 2 trades per index (NIFTY 2 + BANKNIFTY 2), a trade closed in profit after charges ends that
  index's day (`STOP_AFTER_WIN`); trade 1 in loss allows trade 2. Same rules for shadows and replays (charges estimated
  with `paper_charges` for them). Optional break-even stop (+10 % → stop at entry) discussed, not built.
- Live variant **B** (since 26-Oct), shadows A / C / D on the same candles (signals only, never an order, variant tag
  on every row); "no room" skip in every variant. `test_algo_shadows.py`, `test_algo_variants.py`.
- **Postgres is the single source of truth (ADR 0006).** `main.py` reads `DATABASE_URL` (and the Dhan keys) from
  `backend/.env.local` and refuses to start without a reachable database; no JSON fallback (`JsonStore` /
  `PaperJsonStore` remain only as test doubles). The app never reads `logs/*.log` (write-only backup).
  Tables: `algo_events` (ts, trade_date, index, variant, type, setup, message, details, uid; migrated in place from
  the 23-Oct layout), `algo_state` (per index + variant), `algo_levels`, `algo_candles`, `algo_daily_summary` (15:35
  IST, `POST /api/algo/summary` recomputes), `oc_snapshots` (per strike per minute), `pt_orders.variant`.
  The same database also holds another project's tables (`candles`, `option_oi`, `trades`, `signals`, ...): never touched.
- Reports: Algo page Today | Reports. Reports: presets / custom range, index + variant filters, tiles, day-wise table
  (CSV), variant comparison, day view (levels, trades of all variants, decision log with CSV, candles with filter
  values). Today: variant filter on the log (default live), shadows on the index cards, end-of-day comparison after
  15:35. Paper Trading P&L calendar: Manual | Algo. Endpoints `/api/algo/day`, `/api/algo/reports`,
  `/api/paper/pnl?account=algo`, `/api/paper/trades?account=algo`. `algo_reports.py`.
- Import (idempotent): `python scripts/import_legacy.py` (JSON store + algo logs -> Postgres; run on 24-Oct: +4
  toi_session, +1,120 toi_snapshot, +7 pt_orders, +7 pt_trades, +3 pt_positions, +142 algo_candles, +2 algo_levels,
  +2 algo_daily_summary; algo_events +0 because the 23-Oct events were already in Postgres; a second run adds 0).
- Backup: `python scripts/backup_db.py` -> `backend/backups/trading-hub-YYYY-MM-DD.sql` (pg_dump, plain SQL; nothing is
  ever deleted). Tests on Postgres: `test_algo_db.py`, `test_pg_store.py`, `test_paper_store.py` with
  `TEST_DATABASE_URL` pointing at the throwaway database `trading_hub_test` (they TRUNCATE tables).
- Replay: `algo_replay.py --source db|dhan` (Postgres only), Replay accounts, report in `logs/replay-<date>.md`.
- Option-chain snapshots every tracked minute (`chain_snapshots.py`, ATM ±25 strikes) -> `oc_snapshots`.
- 23-Oct review: the feed was not silent from 09:50 (every 5-minute candle 09:25–15:15 had 5 live minutes, filters
  fresh). The page looked dead because candle lines are hidden in the log by default and no rule fired after 09:45
  (both indices below S1 with the breakdown already used; A has no S2 / S3 setups). Ticks did stop at about 15:14,
  with nothing logged: recv() had no timeout (a half-open socket blocks it forever) and staleness was only checked
  when a candle had ticks. Both fixed. That day ran with Postgres (DATABASE_URL set in the console only) while 24-Oct
  ran with JSON, so the 23-Oct events are in Postgres; the page now falls back to the log file.
- Known limits: candles missed while the backend is down are skipped (only the newest closed candle is evaluated);
  the paper P&L page does not separate the Algo account yet (deferred, with replay / backtest and a settings popover).

## S/R level history (branch `feature/sr-level-history`, ADR 0004)
Levels used to be re-ranked on every chain, so they jumped around and old lines vanished. Now the backend decides them
once a minute with a stability rule and records every change; the Dashboard, OI S&R Live and Paper Trading all read
the same levels.
- Backend `sr_levels.py` (pure, parity-tested with `topLevels` on the 21-Oct fixture): per side, the strongest
  outsider replaces the weakest level only when its OI leads by `leadPct` % (10) on `confirmRefreshes` (3) refreshes in
  a row; a level spot crosses or that leaves the range (500) is replaced at once; empty slots are filled at once; slots
  are renumbered nearest first. The tracker runs it on each minute poll of each tracked expiry (`_record_levels`;
  failures are logged, never break Trending OI; failed writes retry). Rows only on change: table `sr_levels`
  (slot, strike, oi in units, valid_from, valid_to, reason open / oi / crossed / range / fill / renumber), or
  `data/sr_<sym>_<expiry>_<date>.json`. A restart resumes from the open rows.
- `GET /api/sr/history?symbol=&expiry=&date=` (current, segments, changes newest first), `GET/PUT /api/sr/settings`
  (shared rule, table `sr_settings` / `data/sr_settings.json`; used from the next refresh).
- Dashboard chart (`fix/dashboard-levels`, 25-Oct): exactly one set of S1–S3 / R1–R3 price lines (`logic/levelLines.ts`,
  existing style, right-axis labels). Level history is still recorded (sr_levels, algo tables) but no longer drawn:
  no segments, faded lines, shift markers, History / Morning toggles, Pin levels or paper entry-zone line.
  **Fix zones** checkbox in the chart head: ticking it stores the levels on the chart with the time in Postgres
  (`dashboard_fixed_levels`, one active set per index + expiry, `GET|PUT|DELETE /api/dashboard/fixed-levels`,
  `dashboard_levels_api.py`); the lines then stay put ("Fixed at 10:15") until unticked. The row under the chart shows
  the live levels (CopyValue), or, while fixed, "fixed → now" per level ("22,500 → 22,400 ↓100", "22,700 —") with
  "2 levels shifted since 10:15". "Level changes today (n) ▸" is collapsed by default. `logic/fixedLevels.ts`,
  tests `fixedLevels.test.ts`, `test_dashboard_fixed_levels.py`.
- OI S&R Live: each Refresh also fetches the history and shows the recorded levels (OI from that refresh); the range is
  the shared rule's. Falls back to its own ranking (with a note) when nothing is recorded.
- Paper Trading (`backend/paper_levels.py`, `frontend/src/apps/paper-trade/logic/levels.ts`): every order saves the
  index's current levels and the spot of that refresh (table `pt_order_levels`, or `order_levels` in `paper.json`;
  nearest tracked expiry when the option's own is not tracked). An open position shows its entry zone, the level
  nearest spot (either side) on the order that opened it: "Zone S1 22,900 · 10:00" under the instrument. When a level
  whose old strike was within 100 pts of the zone changes later (renumbering not counted twice), the row gets a warn
  pill "Level shifted → 22,800" and the page shows one notice per shift (seen ids per day in localStorage). The
  service re-checks open positions every 20 s and pushes a `position` message when a shift appears. Never exits.
  (The Dashboard no longer draws the entry zone; it stays on the Paper Trading position row.)
- Tests: `test_sr_levels.py`, `test_sr_api.py`, `test_paper_levels.py`, `test_paper_store.py` (order levels),
  `test_pg_store.py`; `dashboard/logic/levelHistory.test.ts`, `dashboard.test.ts`, OSR `levels.test.ts`,
  `paper-trade/logic/logic.test.ts`.
- Known limits: never run against a live market yet (the Dhan token was expired when it was built; screenshots used
  fixture data). Levels exist only for tracked expiries (`--track`) and only while the backend runs. The spot saved with
  an order is from the last minute poll, up to a minute old. Several shifts in one minute stack their markers.

## Sidebar
Grouped into collapsible sections from the `group` field in `src/apps/registry.ts` (`GROUPS` sets labels and order):
a header-less top section (Dashboard), "Manual (Paste)" and "Live (Dhan)". The first registry entry is the landing page. Both start open; closed sections are remembered in localStorage (`shell.groups`).
With the sidebar collapsed to icons, section headers become dividers. Helpers + tests: `src/shared/sidebarGroups.ts`.

## Live OI apps (branch `feature/live-oi-apps`)
Live versions of the three paste apps, fed by Dhan through the backend (run `python main.py`, open the app under
"Live (Dhan)"). The paste apps are unchanged: their rendered output was compared on main vs this branch with the same
pastes (identical text).
- Shared UI: `src/shared/live/useLiveChain.ts` (symbol/expiry/auto-refresh Off·15s·30s·1m·3m·5m, default 1m, saved per app;
  paused while the tab is hidden, every 5 min while the market is closed; `manual` mode = Refresh button only),
  `src/shared/live/liveStatus.ts` (Live / Stale after 2× interval / Market closed / Token expired / Paused, tested),
  `src/shared/ui/LiveToolbar.tsx` (toolbar + error / token / stale alerts).
- OI & OI Change Live (`src/apps/oi-change-live/`): `analyzeOptionChain` (moved out of `OptionStrategyApp`, results
  unchanged and tested) on `toOptionChain`. OI in contracts. Grid opens scrolled to ATM.
- Sensibull OI Change Live (`src/apps/sensibull-oi-live/`): `analyzeSnapshot` (moved out of `SensibullOiApp`, unchanged
  and tested) on `toSbSnapshot`, cut to ATM ± R (`logic/range.ts`; Range ±10/15/20/25 in the toolbar, default ±25 so all
  windows 5–25 exist). Value: Change in OI (default) or Closing OI. Ticked windows survive auto-refresh. Lakhs of units.
- OI Support & Resistance Live (`src/apps/oi-support-resistance-live/`): no auto-refresh. Each Refresh click fetches
  the chain and saves one snapshot (first of the day = baseline), stored like pastes under `oi-support-resistance-live.`
  (earlier days dropped). Unchanged Dhan data (market closed / same cached chain) is not saved twice (`logic/saveRule.ts`).
  Snapshot time = backend fetch time. Range / threshold / "Clear today's snapshots" in Settings. The page starts empty
  after navigation: press Refresh (which saves a snapshot).
  Shared with the paste app: `buildView` (moved from the component, tested), `OsrResult.tsx` (result screen moved out
  unchanged; wording via `source`), `createStore(prefix)` in `storage.ts`.
- Shell fix: the topbar title matched apps by path prefix, so `/sensibull-oi-live` showed "Sensibull OI"; now exact.
- `GET /api/option-chain?symbol=NIFTY&expiry=2026-10-27` (`backend/chain_cache.py`, ADR 0002): one cached chain per
  key (10 s open / 5 min closed), one fetch for concurrent requests, last good chain on failure (`meta.stale`).
  The Trending OI tracker fetches through it (always fresh), so its minute fetches also serve the live pages.
  `meta.lotSize` from Dhan's instrument list (fallback table in `chain_cache.py`). `/api/status` shows `chainFetches`.
- `src/shared/dhan/chainAdapter.ts`: `toOptionChain` (NSE model, OI and volume ÷ lot size = contracts) and
  `toSbSnapshot` (Sensibull model, units; "from" OI = Dhan `previous_oi`).
- Field mapping / differences from NSE and Sensibull: change in OI = `oi − previous_oi` (Dhan's settled prior-day
  OI); price change = `last_price − previous_close_price`; IV is Dhan's model; no total buy/sell qty (0); timestamp
  = backend fetch time (Dhan sends none); ATM = strike nearest spot; totals summed over all strikes; Sensibull "from"
  = prior-day close instead of 09:15 OI, and the full chain instead of ATM ±15.
- Fixtures: `python capture_chain.py NIFTY BANKNIFTY` (reads `backend/.env.local`) writes the raw response to
  `backend/fixtures/` and the API body to `frontend/src/shared/dhan/__fixtures__/`. Current ones: 21-Oct-2026 after close.
- Tests: `backend/test_chain_cache.py`, `src/shared/dhan/chainAdapter.test.ts`.

## PCR Trend Analysis (branch `feature/pcr-trend-analysis`)
Replaces the father's Excel "Trend Analysis" sheet. Manual (Paste) app only, no backend, not on the Dashboard.
- Two paste areas (Sensibull OI response, NSE option-chain response), **Calculate**; each read paste collapses to
  "source · time · spot ✓ · Edit". Parsers are the existing ones (`sensibull-oi/logic/sensibull.ts`,
  `option-strategy/logic/optionChain.ts`), imported as other apps already do; their results are unchanged.
- Rule (agreed with the sheet's author, 2026-10-25): **today's OI = yesterday's OI + today's change**. Rows per strike:
  CE yesterday OI, CE OI chg, CE today OI, Strike PCR, PE yesterday OI, PE OI chg, PE today OI.
  Strike PCR = PE today OI ÷ CE today OI; source PCR = Σ PE today OI ÷ Σ CE today OI; Final = average.
- Model (`logic/sources.ts`), all in units: Sensibull today OI = `to_*_oi`, change = `to − from` (from = 09:15 =
  yesterday's close; a chart starting later is flagged); NSE `openInterest` / `changeinOpenInterest` × lot size
  (`config/settings.ts` LOT_SIZE: BANKNIFTY 30, NIFTY 65). Shown in lakhs like the sheet. Sensibull's `to_time`
  after the close is capped at 15:40 IST.
- Window (`logic/pcr.ts`): ATM (strike nearest spot, lower on a tie) ± N strike steps (step = most common strike gap;
  N = 10, Settings). Verdict < 0.9 Down side, > 1.1 Up side, else Sideways (on the 2-decimal value shown; thresholds
  in Settings, saved in localStorage `pcr-trend.settings`).
- Checks: different index or expiry → error, nothing calculated; > 5 min apart → warning; ATM differs → note.
- Verified on the real 23-Oct-2026 BANKNIFTY pastes (expiry 27-Oct-2026, 15:40, the Excel's day): NSE × 30 equals
  Sensibull at every strike; both PCR 0.97, Final 0.97 → Sideways. The Excel showed 1.01 / 0.50 / 0.75 Down side
  because its NSE block added the change on top of today's OI (counted twice) and had typing slips (53,600 CE,
  54,600 / 54,700 PE, NSE 54,300 CE chg); a test pins the sheet's Sensibull cells against the paste.
- Open: thresholds and the Excel's "Direction" box (Long Build Up, Strong Up Trend, …) still to confirm; not built.

## Premium Analysis (branch `feature/premium-analysis`)
Replaces Naveen's Excel: which strikes' premiums moved most for the spot move between two NSE snapshots.
Open the app, paste snapshot A (earlier) and B (later); each collapses to "A · 13:51 IST · Spot 54,725.40 ✓" (Edit to
re-paste). The parsed snapshots (compact, not the raw JSON) and the toggles are kept in localStorage (`premium-analysis.*`).
- Parser: the OI & OI Change `parseOptionChain` (now also reads the older `bidprice` / `askPrice` when `buyPrice1` /
  `sellPrice1` are missing; v3 results unchanged). Checks: same symbol, same expiry, B later than A (Swap button).
- `logic/premium.ts`: spotMove = spotB − spotA; per strike and side chg = premB − premA, chgPct = chg ÷ premA × 100,
  ratio = |spotMove| ÷ |chg| (lower = premium moved more), efficiency = chg ÷ spotMove (CSV only). Basis LTP or
  Mid = (bid + ask) ÷ 2. Premium 0 / no bid or ask (Mid) in either snapshot = "No trades" for that side; chg 0 or
  spot move 0 → ratio "—". Top movers: chg > 0 only, by points or %, ties to the lower ratio, top 10 per side.
- Screen: toolbar (index · expiry from the paste, LTP / Mid, Clear), summary strip (spot A → B, spot move, PCR at B
  = put OI ÷ call OI, ATM A / B), Top movers (click a row → full table scrolls to the strike and flashes it),
  mirrored AG Grid table with ATM A / ATM B tags, CSV.
- Tests: `logic/premium.test.ts` (the Excel reference values: 54,000 CE +73.05 / 4.14% / 3.44, 54,000 PE −41.35 /
  6.08, 55,000 CE +52 / 4.84, 54,900 CE +7.20 / 34.93, 54,100 CE No trades; Mid; zero handling; top movers),
  `logic/snapshots.test.ts` (parsing, validation). The fixtures are NSE-shaped files built from those reference
  LTPs with made-up bid / ask / OI; no real 13:51 / 15:40 responses were available. Swap in real ones when captured.

## OI Support & Resistance
Port of the Strike Desk HTML (index3.html), S/R part only. Open the app, pick index + expiry, Open the NSE link,
paste the JSON, Analyze.
- R1–R3 / S1–S3 = top 3 call OI from spot to spot + range / put OI from spot − range to below spot,
  numbered nearest first. PCR (all strikes), max pain, days to expiry.
- First paste of the day = baseline. Later pastes are compared with the baseline and the previous paste
  (±threshold %, default 10), plus a zone (strike ±1) comparison, "R1 moved" messages and a trend table.
- Colors follow the seller's view: rising put OI at support / falling call OI at resistance = green;
  falling put OI / rising call OI = red.
- Pastes are kept in localStorage per index + expiry + day (`oi-support-resistance.snaps.*`); earlier days are
  deleted on the next save. Settings (range, threshold) are in the Settings popover.
- Differences from the HTML: zone uses the real strike step (the HTML capped it at 50, so BANKNIFTY zones were
  the strike alone); one baseline per index + expiry instead of one per day; IST times; no risk/reward calculator
  (planned as its own page).
- Tests: `logic/levels.test.ts`, `logic/snapshots.test.ts` (Bank Nifty 16-Oct-2026 fixture).

## Copy values (2026-10-21, `fix/live-ui-polish`)
`src/shared/ui/CopyValue.tsx` shows a formatted number (22,900) with a copy button that copies the raw value
(`rawNumber` in `src/shared/clipboard.ts`: "22900", "22985.40", ASCII "-"). Icons are inline SVGs in
`src/shared/ui/icons.tsx`. The button shows on row / tile hover or keyboard focus (space always reserved), swaps to a
check + "Copied" (or "Copy failed") for 1.5 s. `copyText` uses the Clipboard API, else a hidden textarea +
execCommand (file:// pages). Used in OI S&R (paste and live): Strike column of both level tables, Spot and Max pain.
"Copy levels for chart" also uses raw values now: spot was rounded to 1 decimal ("55844.0"), it is now "55844" /
"22811.35". The red / green left edges on the Resistance / Support cards were removed (the green one read as a stray
bar after the Resistance table).

## Paper Trading (branch `feature/paper-trade`, spec `docs/features/paper-trade.md`)
SIMULATION ONLY: fills are computed by `backend/paper_engine.py` against the live Dhan feed; no order endpoint is called.
Run the backend (`python main.py`), open Paper Trading. Steps 1–4 of the spec are built; step 5 (attached SL/target) is not.
- Backend: `paper_engine.py` (fill rules, funds, 09:15–15:15 session, 15:15 square-off), `paper_charges.py` (all rates),
  `dhan_feed.py` (binary feed parser + reconnecting client), `paper_api.py` (service, routes, WebSocket), `pt_` tables in
  `schema.sql` / `store.py` (`data/paper.json` without `DATABASE_URL`), option list from Dhan's instrument CSV in
  `instruments.py` (lot sizes, strikes, security IDs; cached per IST day).
- Frontend `src/apps/paper-trade/`: Trade (full option chain with B/S, positions, open orders, order ticket),
  Orders (order book + fills per day, CSV), P&L (FY calendar heatmap, month table, day trades, CSV).
  Shared: `src/shared/api.ts` (also used by Trending OI), `src/shared/ui/Heatmap.tsx`, `Segmented`, `Status`,
  `--heat-*` and `--backdrop` tokens.
- Each day opens with capital + net P&L of earlier days. Capital change / reset need no open positions or pending orders.
- Tests: `test_paper_engine.py`, `test_paper_charges.py`, `test_dhan_feed.py`, `test_paper_api.py`, `test_paper_store.py`,
  `test_instruments.py`; frontend `paper-trade/logic/*.test.ts`. Postgres store tests need `TEST_DATABASE_URL`.

- Option chain UI (2026-10-21, `fix/live-ui-polish`): CALLS / Strike / PUTS group header row (call / put header tints
  toned down), ITM cells shaded with the new `--itm-soft` token (calls below spot, puts above; the ATM row keeps its
  highlight), a live spot line with a "NIFTY 22,957.05" pill between the two strikes around spot (`logic/chain.ts`
  `itm`, `spotGapAfter`, tested), and an ITM legend in the card head. Stat tiles wrap long text (`ui.css`).
  At ~1280px the chain card is narrower than the table, so it scrolls sideways (unchanged from before).

- Full option chain (2026-10-27, `fix/full-option-chain`): every strike of the expiry (`/api/paper/chain` already
  returned them all; the page used to cut ATM ±10), opened with ATM in the middle (again on a new symbol / expiry /
  Strikes choice, never while scrolling). "Strikes" selector ±10 / ±20 / All (default All, `paper-trade.strikes` in
  localStorage). `OptionChain.tsx`: only the rows in view + 5 either side are rendered (spacer rows, measured row
  height) and subscribed; the subscription follows the scroll 300 ms after it stops (the backend sends at most 100
  instruments per feed message). Rows without a live tick show the shared option-chain cache (`GET /api/option-chain`,
  re-read every 60 s; also gives spot before the first index tick). Open positions and pending orders always stay
  subscribed (page + backend `_sync_feed`). Sticky header (`border-collapse: separate` for the sticky rows).
  Shared strike helper `src/shared/chain/strikes.ts` (`strikeList`, `strikeWindow`, `visibleRange`, `centerScrollTop`)
  for the Scalper's strike dropdowns. Tests: `shared/chain/strikes.test.ts`, `paper-trade/logic/chainFeed.test.ts`
  (real 261-strike NIFTY chain), `test_paper_api.py::test_chain_returns_every_strike_of_the_expiry`.

Known limits / open:
- Never run against the live Dhan feed yet: record frames with `backend/capture_feed.py` on a trading day
  (enables `test_captured_frames`) and check Dhan's LTT time zone.
- Charges are hand-worked, not yet checked against Dhan's brokerage calculator. STT is 0.15% (from 1-Apr-2026),
  the spec says 0.1%: decision pending.
- The instrument CSV (~26 MB) is downloaded twice a day (stock IDs and option list are separate caches).
- Positions held when the backend is down at 15:15 are squared off at the next start, at the then-current price.

## Trending OI grid (2026-10-21, `fix/live-ui-polish`)
UI only, numbers unchanged. Sentiment and "OI H/L Break" (was "Day High/Low Diff. in OI"; renamed because "Day H/L Break"
is already the index spot-break column) use soft design-system pills, centred (cells carry `.ds`, `trending-oi.css`).
Headers are one line with the long form and formula in `headerTooltip`. Up to 20 rows the grid sizes to its rows
(`domLayout autoHeight`), above that it is 640px and scrolls. The thin "column" after Time seen while scrolling sideways
is the next column sliding under the pinned Time column, not a real column. The grid container carries `.ds`, so every
pill in it (Strength, Dir Chg %, D.H.B./D.L.B., LIVE, Sentiment, OI H/L Break) is the soft design-system pill.

## Design system
`src/shared/tokens.css` (global) and `src/shared/ui/ui.css` + `src/shared/ui/index.tsx` (scoped to `.ds`),
from the trading-hub-feature skill. See `docs/adr/0001-scoped-design-system.md`. Older apps are not migrated yet.
Shared helpers added: `signed()` in `src/shared/grid.ts`, `copyText()` in `src/shared/clipboard.ts`.

## Not built yet
Strategy engine (ORB, Supertrend flip), paper trading, live orders, Alembic migrations, strategy docs.

## Known limits
- Paste-based apps depend on NSE's browser session (empty JSON when it has expired).
- Backend: minutes while it is down are not recorded; Dhan tokens expire about daily.
