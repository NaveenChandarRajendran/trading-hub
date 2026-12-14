# Trending OI Algo – Tight Exits (NIFTY, PAPER ONLY)

Naveen's rules (14-Dec-2026), with his answers to the plan's six questions. This is a second paper algo with the **same
entries as the Trending OI Algo** ([trending-oi-algo.md](trending-oi-algo.md)) and **new exits**.

- **Its own records:** strategy and paper account "Trending OI Algo – Tight Exits" (kind algo, naveen, ₹5,00,000),
  tables `toi_tight_*`, and settings under slug `trending-oi-tight`. See ADR 0019.
- **Numbers:** every number is in `backend/toi_tight_config.py` (DEFAULTS) and can be changed on the algo's Settings
  page; each change is logged old → new. An open trade keeps the exit settings it was opened with (`o["tight"]`).
- **The exit profile** (`tight`) is fixed in the config. It is not a setting and the API refuses it.
- **Code:** `backend/toi_tight_logic.py` (built on the classic rules in `toi_algo_logic.py`, which it never changes) and
  `backend/toi_tight_service.py` (`ToiTightService`, a subclass of the classic service, which it never changes).

The CE side is described below; PE mirrors it. **R** = |entry index − initial index stop| in points. "In favour" is
measured on the NIFTY index from the entry spot.

## Entries: identical to the Trending OI Algo
- Direction, the no-trade filters, the pullback that holds, the 1 ITM strike with the ATM / 2 ITM fallback, entries
  09:45–14:30, at most 2 trades a day, and the day-low / day-high stop are all the classic algo's rules. The stop is
  skipped when it is more than 0.6 % of spot away.
- The −2 % of capital entry block also stays, but the day stop below fires first.
- After an **index stop** (never moved) or a **premium stop**, no new entry in that direction for the day. Breakeven,
  lock-stop, premium-trail, time-stop, target, day-stop and square-off exits do **not** block the direction.
- Both algos take their entries independently, each in its own account.

## Size (rules 3, 11)
Sizing happens at the fill, with the chosen strike's price (the live LTP, else the chain's last price) and delta (the
chain's, else `deltaFallback` 0.6):

- est. loss per lot = lot size × min(delta × stop points, `premiumStopPct` % × option price)
- lots = min(`entryLots` 2, floor(`riskPerTradeMax` ₹5,000 ÷ est. loss per lot))

Other rules:
- **0 lots** → no entry ("No entry: risk too large: …"). The entry isn't counted.
- **`riskSkipNotSizeDown`** (default false): when true, a trade that fits fewer than `entryLots` is skipped instead of
  sized down.
- **With the premium stop off,** the estimate is the index stop alone: lot size × delta × stop points.
- **Half risk:** once the day's net (realized + unrealized − charges) is ≥ `dayProfitProtect` ₹8,000, the next entry
  sizes on half of `riskPerTradeMax`.
- Every entry logs the numbers ("Size: est. loss per lot … = 2").

## Stops (rules 1, 2, 5). Stops only ever tighten.
- **Index stop:** the day low (CE) / day high (PE) at entry, as in the classic algo.
  - With **`maxStopPts`** > 0 (default 0 = no cap), it is the nearer of that and entry − `maxStopPts` (CE) /
    entry + `maxStopPts` (PE).
  - R is measured to that stop, and the 0.6 % skip check applies to it.
- **Premium stop:** exit all when option LTP ≤ average × (1 − `premiumStopPct` 25 %). It follows the average after a
  pyramiding add. Whichever stop hits first wins. **`premiumStopPct` 0 = off.**
- **Ladder,** on the best excursion so far:
  - at `beAtR` **0.75R** → breakeven: exit all when option LTP ≤ the average;
  - at `lock1AtR` **1.5R** → the index stop moves to entry + `lock1R` **0.5R** in favour;
  - at `lock2AtR` **2.0R** → the index stop moves to entry + `lock2R` **1.0R** in favour.

  A lock that would loosen the stop is skipped (logged). Every stop move is logged.

## Adds (rule 4)
- **Averaging is off** (`averagingEnabled` false).
- **Pyramiding** stays: +`pyrAddLots` 1 up to `pyrMaxLots` 4, on the classic algo's swing + pullback conditions
  (Trending OI still valid, entry hours, before the partial). Each add must keep the loss if a stop hits now ≤
  `riskPerTradeMax`. That loss is the smaller of:
  - the index stop (classic formula, delta-estimated);
  - the premium stop: average after the add × 25 % × qty.

## Partial and the rest (rules 6, 7)
- **First partial:** at `partialAtR` **1R** in favour or the first usable OI level (≥ `partialMinPts` 20 points
  beyond the entry), whichever comes first. Sell half the lots, rounded down, at least 1. There is no second partial.
- **With 1 lot open:** no sale at that point. The premium trail starts there, from the LTP at that moment; the ladder
  goes on.
- **The rest exits** on the first of:
  - **final target:** the second usable OI level, or `finalTargetR` **2.5R** in favour, whichever comes first (this
    still holds when the partial came at 1R before the first level);
  - **premium trail:** option LTP ≤ (1 − `premiumTrailPct` 20 %) × the highest LTP since the trail started (after the
    partial: from the partial's fill price);
  - any stop above (index / lock / breakeven / premium);
  - the 15:15 square-off.
- There is no Supertrend trail in this algo.

## Time stop (rule 8)
If the trade hasn't been `timeStopR` **0.5R** in favour at any point within `timeStopMin` **45** minutes of the entry
fill, it exits all at that moment (logged with the best excursion). **`timeStopMin` 0 = off.**

## Day and week stops (rules 9, 10). This account only.
- **Day stop:** when this account's day P&L (realized + unrealized − charges) ≤ −`dayLossExit` ₹6,000, it exits
  everything and takes no new entries today. This is checked on every NIFTY tick and every second. It never touches
  the classic algo's (or any other) account.
- **Week stop:** when this account's net from Monday to now ≤ −`weekLossStop` ₹10,000, there are no new entries until
  next Monday. Net from Monday = earlier days' realized − charges + today's day P&L. It is checked as each candle
  closes, before that candle's decisions. An open trade keeps its own exits.
- Both halts are kept in the day's state, so a restart doesn't resume entries. The day stop also sends a Telegram
  alert.

## Order of the checks on each tick
1. 15:15 square-off.
2. Update the best excursion, then the ladder.
3. Index / lock stop.
4. Premium stop.
5. Breakeven.
6. Premium trail.
7. Time stop.
8. The partial point.
9. The final target.

Ticks are the NIFTY index ticks, with the option's LTP; the same checks run on the 1-second timer. Adds and the
direction / filter verdicts run 10 s after each candle closes, as in the classic algo.

## The 2026-12-14 PE trade under these rules (test_toi_tight.py)
Entry 10:18 at 25,942.20, stop 26,045.05 (R 102.85), 2 lots @ ₹130, S1 25,800, S2 25,700, replayed on that day's
1-minute NIFTY and 26000 PE:

| Time | What happened |
|---|---|
| 11:32 | Breakeven armed (0.75R) |
| 12:05 | Half sold at 1R (index 25,831.85): 1R comes before S1 |
| 12:30 | Premium trail sells the last lot at ₹180.60 (20 % off the ₹240 high) |

Trade P&L: **+₹8,619**. The classic algo took the same entry and exited at its 12:33 Supertrend trail.
