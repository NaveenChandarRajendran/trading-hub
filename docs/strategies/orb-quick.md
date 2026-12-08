# ORB Quick (NIFTY, PAPER ONLY)

Naveen's spec (6-Dec-2026). A separate paper algo next to the ORB Algo (docs/strategies/orb.md), whose rules, config and
results it does not touch. It reuses the ORB Algo's pieces: the live feed and 1-minute candles, the catch-up from Dhan's
history, the liquidity rule, the paper engine with a per-account square-off (ADR 0013), the kill switch, the feed
watchdog, and the events / state / summary tables pattern.

Every number is in `backend/orb_quick_config.py` (DEFAULTS) and can be changed in the algo's Settings. Each change is
logged with old → new, the time and the user; new decisions use it at once, and an open trade keeps its target, stop and
lots. Code: `backend/orb_quick_logic.py` (rules, pure), `backend/orb_quick_service.py` (runner), records through
`backend/orb_store.py` (tables `orb_quick_*`). Own paper strategy and account "ORB Quick" (kind algo, naveen, ₹5,00,000).

## Data
- NIFTY index **1-minute candles**, 09:15-aligned, from the live feed (Dhan's intraday history after a late start or a
  restart). Each candle is evaluated once, when it has closed.
- **Opening range (OR)** = the high and low of the candles in the first `orMinutes` (15) minutes: 09:15–09:29. It locks
  with the 09:29 candle; the **09:30 candle is the first signal candle**.
- No OR size filter, no gap / open filter, no time cutoff for entries (a break at 09:30, 11:00 or 14:00 is valid), no
  pullback or retest waiting.

## Trade 1: the breakout (5-point buffer, from 8-Dec-2026, ADR 0017)
- The first 1-minute candle that **closes at or above OR high + 5 → buy CE**; **closes at or below OR low − 5 → buy
  PE** (NIFTY spot points, `breakoutBufferPts`, default `BREAKOUT_BUFFER_POINTS` = 5).
- A candle that goes beyond the level only by its wick, or closes beyond it by less than 5 points, is **not a
  breakout**: it is logged as an info line ("closed X, only Y pts above OR high, need 5") and the algo keeps waiting.
- Entry: when a candle confirms the breakout, the order goes in at the **start of the next candle** (a market order as
  soon as the confirming candle has closed). There is no extra condition on the next candle.
- Why: on 7-Dec-2026 NIFTY sat on the OR level. A close 1–3 points above it was taken as a breakout and stopped out,
  then the reversal was stopped out too, while the market only held the level.
- Exits are on the **option premium** (its LTP, checked on every tick, not on a candle close):
  **target = entry price + 20**, **stop = entry price − 10** (`targetPts`, `stopPts`; entry price = the fill).
- Target hit → **done for the day**.

## Trade 2: the reversal (only after trade 1's stop)
- After trade 1's stop, wait for the first 1-minute candle that **closes back inside the OR by at least 5 points**
  (the same buffer):
  - trade 1 was CE → a close **at or below OR high − 5** (and not below the OR low) → buy PE;
  - trade 1 was PE → a close **at or above OR low + 5** (and not above the OR high) → buy CE.

  A close back inside by less than 5 points is ignored (logged, keep waiting). If the candle during which the stop hit
  closes inside by 5, that candle counts. The entry is at the start of the next candle.
- Same exits: premium target +20, stop −10.
- After trade 2 closes (target, stop or 15:25) → done for the day.
- **At most `maxTrades` (2) trades a day.** A second break of the same side after trade 1 is ignored. A close beyond
  the other side (without an inside close first) is not a reversal signal either. With `maxTrades` = 1 there is no
  trade 2.

## Orders
- Strike: **1 ITM** (`strikeOffset` = 1). ATM = the strike nearest the spot at the signal close (a tie goes to the lower
  strike). CE: `strikeOffset` strikes below ATM; PE: above. Example: spot 25,696 → ATM 25,700 → CE 25,650 / PE 25,750.
- Expiry: the nearest weekly (the next weekly on an expiry day).
- **4 lots** per trade (`lots`). All 4 are bought in one order and sold in one order (target, stop, 15:25, kill switch).
- Liquidity: the ORB rule (traded today, live bid and ask). Not liquid → no trade, logged with the reason. There is no
  fallback to another strike.
- Market orders in the paper engine: the entry fills at the ask; exits sell at the bid.

## Common
- Every open trade is sold at **15:25** (`squareOff`). The account's paper engine takes orders until, and squares off at,
  15:25 (ADR 0013); the candle closing at 15:25 is not evaluated.
- Guards (as the ORB Algo):
  - **Kill switch:** no new entries; or no new entries and exit all.
  - **Feed watchdog:** no NIFTY tick for 120 s → no new entries until ticks return.
  - **Day loss stop:** no new entries once the account's day P&L (realized + open − charges) reaches −2 % of
    ₹5,00,000 (`dayLossStopPct`).
- A signal that can't be taken (kill switch, stale feed, day loss, not liquid, not filled) is logged as a **skip**, and
  that trade is not taken later.
- **Restart / late start:** today's candles come from Dhan's history and run through the rules first (catch-up). The OR
  and the state are right at once, but a signal from a candle that closed while the algo was not running is **missed**
  (logged, not traded). An open trade is read back from Postgres (`orb_quick_state`) and checked against the paper
  account: if the account no longer holds it, it is closed at the last sell. Otherwise its target and stop are checked
  again from the next tick on.

## Records
- Tables:
  - `orb_quick_events`: every decision (types: or, signal, skip, entry, exit, info, settings, feed, heartbeat, error);
  - `orb_quick_state`: the state after every change;
  - `orb_quick_daily_summary`: the 15:35 summary per trade type (breakout / reversal: trades, wins, losses, premium
    points, spot points, gross P&L, charges, net P&L).
- Each trade records:
  - its type (breakout / reversal), side, option, lots and quantity;
  - entry and exit premium, and the premium points (exit − entry);
  - entry and exit NIFTY spot, and the spot points (CE: exit − entry; PE: entry − exit);
  - the exit reason (target / stop / 15:25, or kill switch);
  - gross P&L, charges and net P&L;
  - the best premium reached while it was open.
- A heartbeat every 15 min includes the open trade's current premium and P&L.
- Messages name the trade once: the log's setup column shows the trade type, so the message text doesn't repeat it.

## Confirmed by Naveen (6-Dec-2026; first taken as defaults)
- A breakout that is **skipped or missed ends the day**. Trade 2 exists only after trade 1 was taken and hit its stop.
- A **skipped or missed reversal** ends the day too.
- Trade 1 closed by **15:25 or the kill switch** (not by its stop) → no trade 2.
- An exit that doesn't fill (no bids) is retried on the next tick; the trade stays open meanwhile.
- The breakout needs a close at or above OR high + 5 (at or below OR low − 5). "Back inside" for the reversal is
  within the OR, at least 5 points from the side that broke (8-Dec-2026; before: any close above the high, and any
  close inside).

## Replay (`backend/orb_quick_replay.py`, 8-Dec-2026)
`python orb_quick_replay.py --day 2026-12-07` runs one past day through the same rules as live
(`orb_quick_logic.replay_day`), with and without the breakout buffer (`--buffers 0,5`), and prints both trade lists
side by side (time, side, strike, entry, exit, reason, premium and spot points, gross, charges, net). `--log` also prints
each rule's decision log. Read-only Dhan history (NIFTY index and the chosen options' 1-minute candles), cached in
`backend/data/orb_quick_history/`; no orders, no database.
- Entries fill at the open of the minute after the signal. Exits are judged on the option's 1-minute high / low (not
  ticks); when target and stop fall in one minute, the stop is taken. 15:25 exits at that minute's close.
- Only days whose option expiry is still in Dhan's instrument list can be replayed (the options' IDs come from it), so
  run a day before its weekly expiry passes.

