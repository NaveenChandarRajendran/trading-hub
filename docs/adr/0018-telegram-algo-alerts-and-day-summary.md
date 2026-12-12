# ADR 0018: Telegram reports the algos, and one day summary

Date: 12-Dec-2026. Status: accepted (Naveen's request). Extends ADR 0015 (the PAPER-only Telegram bot).

## Context
The bot only knew about its own "Telegram" strategy. It sent a message for every exit of a manual trade, and a day
summary of that strategy alone. Naveen wants to follow the paper algos when he is away from the screen, and to get one
summary of the whole day instead of a message for each manual trade.

## Decision
- **Algo entries and exits, as they happen.** This covers ORB Quick, ORB Algo, Trending OI Algo and OI Breakout Algo,
  in paper mode only.
  - Entry: the algo, the contract, lots and qty, the fill price, and the algo's target / stop / reason when it stores
    them.
  - Exit: the reason (TARGET / STOP / 15:25 SQUARE-OFF, or a "Why:" line), entry → exit price, net with gross and
    charges, and the algo's net for the day so far.
  - Trending OI also reports its adds and partial exits.
- **One hook.** Every paper algo trades through `AlgoBroker`, which now has `listeners`: a function called for each
  FILLED order. The engine's own square-off is included. A listener error is logged and never stops a trade.
  `algo_alerts.AlgoAlerts` queues each fill and sends it 2 s later, so the algo has stored its target / stop first.
- **Exit reasons.**
  - ORB and ORB Quick exit orders are now tagged `"... exit: <reason>"`. This only changes the label.
  - Trending OI tags already carry the reason. The engine square-off uses the order's "Auto square-off HH:MM".
  - The OI Breakout keeps its entry tag on the exit (its tests and reports rely on it), so its reason is read from the
    algo's closed trade.
- **Manual trades: no automatic messages.** SL, target, 15:20 and exits made in the app send nothing. Replies to the
  user's own commands stay: `/entry` with its Confirm button, `/exit` and `/exitall` (their fill is replied to),
  `/pnl` and `/trades`. The Dhan-token warning also stays.
- **One day summary at 15:31 IST** on trading days (not resent after a later restart before 15:45). It is built from
  the paper store, the same records as the Strategies P&L diary:
  - the total (net, trades, won / lost, gross, charges);
  - per algo: net, won / lost, and one line per trade with its reason ("off today" / "signals only" when not trading);
  - the manual Telegram strategy, every trade tagged `bot` or `app` (by the entry order's source);
  - month to date: the net of all of these from the 1st of the month to today, and the count of trading days.
- Read-only: `algo_alerts.py` places no order and imports no Dhan client. It is in the bot's paper-only guard test.

## Consequences
- The phone gets 2 messages per algo trade, plus one summary. Manual trades show only in the summary and in command
  replies.
- An algo in signals mode trades nothing in the paper engine, so it has no live messages.
- Changing an algo's open-trade fields can drop a line from its entry message, but never the message itself.
