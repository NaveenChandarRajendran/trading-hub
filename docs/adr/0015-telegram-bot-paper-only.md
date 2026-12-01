# ADR 0015: Telegram bot, paper trading only

Date: 1-Dec-2026. Status: accepted.

## Context
Away from the PC (gym etc.), Naveen watches the Dhan chart on his phone and wants to act on a setup: send a command,
have a simulated trade recorded at the live price, and get told when its stop or target hits. It must never be able
to place a real order.

The backend already has a full paper engine (`paper_engine.py` + `paper_api.PaperService`). It has realistic fills from
the live depth, charges, OCO target / stop, the square-off, restart recovery, and persistence in the `pt_` tables. It
feeds Paper Trading, Power Scalper, the P&L diary and Growth Plan. A separate trade table with its own polling loop
was considered and rejected. It would duplicate the engine, poll Dhan's rate-limited quote endpoint, and keep the
trades out of every report.

## Decision
- **Paper only, structurally.** The bot trades only through `PaperService` (`place_order`, `set_protection`,
  `exit_position`, `exit_all`), and that service runs the pure, in-memory `paper_engine`. The bot modules
  (`telegram_bot.py`, `telegram_desk.py`, `paper_trading.py`) never import the Dhan client, `requests` or `httpx`.
  Prices come from the paper service's read-only live feed. `dhan_client.py` has no order endpoint and gets none.
  `test_telegram.py::test_the_bot_has_no_path_to_real_orders` fails the build if order words or other imports appear.
  Every message that shows a trade starts with "📝 PAPER".
- **Its own strategy.** Trades go into a manual strategy named "Telegram" (₹1,00,000), created on first start for
  `TELEGRAM_USER` (default naveen). Its P&L stays separate in the P&L diary, and it can be viewed in Paper Trading.
- **Account rules** (new `PaperService.set_rules`, kept across days and restarts):
  - last entry and auto square-off at **15:20**, on the per-account square-off of ADR 0013;
  - **target on LTP** (new opt-in `PaperEngine(target_on_ltp=True)`): the OCO target triggers when LTP ≥ target and
    sells at the bid.

  The stop already worked this way (an SL-M that triggers on LTP ≤ stop and sells at the bid). Entries are market
  BUYs at the best ask; `/exit`, `/exitall` and EOD sell at the bid. Every other account is unchanged: its target is
  still a LIMIT SELL that fills when bid ≥ target.
- **One open trade per contract.** The engine keeps one position (and one SL / target pair) per contract, so a second
  `/entry` on an open contract is refused.
- **Transport.** python-telegram-bot 22.5, long polling (outbound only). There is no HTTP route and no
  `AuthMiddleware` change. The bot runs in its own thread with its own event loop, started and stopped in the app's
  lifespan, and only when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_CHAT_ID` are set.
  - Updates from any other chat are logged and ignored.
  - Updates queued while the backend was down are dropped at start, so an old `/entry` never runs.
  - Preview buttons expire after 60 s, and Confirm re-reads the price (the engine fills at the ask at that moment).
- **Alerts.** A Dhan token expiry is sent once per expiry (from the feed status). A day summary is sent at 15:31
  (between 15:31 and 15:45, so an evening restart doesn't resend it).

## Consequences
- Telegram trades get the same fills, charges and reports as every other paper trade; nothing new to keep in step.
- P&L in messages: gross = (exit − entry) × qty; charges from the engine; net = gross − charges.
- If the backend is down, nothing is watched (as for every paper strategy). On restart, open trades reload with their
  SL / target, and the 15:20 rule is applied again.
- Without live ticks (token expired, feed down) SL / target can't trigger. The token alert says so.
