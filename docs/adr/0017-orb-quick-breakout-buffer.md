# ADR 0017: ORB Quick needs a 5-point close beyond the level

Date: 8-Dec-2026. Status: accepted (Naveen's correction). Changes ORB Quick only (ADR 0016); the ORB Algo and the other
algos are untouched.

## Context
On 7-Dec-2026 NIFTY traded right at the ORB Quick opening-range level. A 1-minute candle closed only about 1–3 spot
points above it. The algo took that as a breakout and bought, price came back to the level, and the trade hit its stop.
The reversal trade was then taken and stopped too, all while the market only held the level.

## Decision
- **Breakout:** a 1-minute candle must close **at or above OR high + 5** (CE) or **at or below OR low − 5** (PE), in
  NIFTY spot points. A wick beyond the level, or a close beyond it by less than 5, is not a breakout. It is logged as an
  info line, and the algo keeps waiting.
- **Reversal after a stop:** the close must be back inside the OR by at least 5 points:
  - after a CE: OR low ≤ close ≤ OR high − 5;
  - after a PE: OR low + 5 ≤ close ≤ OR high.

  Closer than that is ignored (logged).
- **Entry:** a market order as soon as the confirming candle has closed, i.e. at the start of the next candle. This is
  the same flow as before, with no extra condition on the next candle.
- **Config:** `orb_quick_config.BREAKOUT_BUFFER_POINTS = 5` is the default of the setting `breakoutBufferPts`. It is
  editable in the algo's Settings (0–200; each change logged with old → new, the time and the user). It is read on
  every candle, so a change applies to the next decision.
- Unchanged: the +20 / −10 premium exits on every tick, max 2 trades, done after a target, 1 ITM, 4 lots, liquidity,
  15:25, the guards, and the restart catch-up.

## Consequences
- Fewer false breakouts while NIFTY sits on a level. The cost: an entry about 5 points later on a real break, and no
  trade on a break that never gets 5 points away.
- The reversal window shrinks by the buffer. With an OR narrower than the buffer there can be no reversal (and with
  0 the old rule is back, with "at or above" instead of "strictly above").
- Messages show the level, the buffer and the close, e.g. "The 09:47 candle closed 25,712.3 ≥ OR high 25,705 + 5 → buy
  CE at the next candle".
