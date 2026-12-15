# ADR 0020: Trade Recap: a read-only per-minute P&L recorder on its own connection

Date: 15-Dec-2026. Status: accepted (Naveen). Feature: Trade Recap (Trading → Trade Recap).

## Context
Naveen wants to see each paper account's P&L through the day (peak, low, how much was given back, where the trades
were) and to overlay accounts, for example the classic Trending OI Algo against Tight Exits.
- Nothing stores intraday P&L: the paper store keeps fills, orders and end-of-day positions only.
- Rebuilding the curve afterwards would need every option's minute prices, and expired options leave Dhan's instrument
  list.
- Constraints:
  - No algo's behaviour, code, settings or tables may change.
  - The shared Postgres pool must not get more load (ADR 0019 follow-up: it ran out in market hours).
  - Nothing may block the engines or the feed.

## Decision
- **A recorder samples the live engines once a minute** (`backend/pnl_recorder.py`): at hh:mm:03, 09:15–15:30 IST on
  trading days (`holidays.py`).
  - **Sources:** every account active that day, i.e. each algo's broker (OI Breakout, classic Trending OI, Tight
    Exits, ORB, ORB Quick) and every paper-service book loaded that day (Paper Trading, Scalper, Trade Window,
    Telegram).
  - **Numbers:** realized, unrealized (from the LTPs the engines already hold: no Dhan call) and charges. net =
    realized + unrealized − charges.
- **Locks:**
  - One engine lock at a time, taken with a 200 ms timeout.
  - If the lock is busy, that source is skipped for the minute: a gap, logged once.
  - Under the lock it only copies numbers. No database, network or instrument lookup.
- **Storage:**
  - One batched insert of all accounts per minute into `th_pnl_minute` (PK trade_date, account_id, minute; minute =
    IST "HH:MM").
  - It uses its own 2-connection pool (`RecapDb`), never the shared one.
  - A failed write is kept and retried with the next minute. Nothing is ever raised into an engine or the feed.
  - Contract labels go to `th_recap_contract`, looked up outside any lock, so markers stay readable after expiry.
- **No backfill, no interpolation:** a restart resumes, and the minutes it missed stay gaps. Days before the
  recorder's first day have no curve.
- **Read path** (`backend/recap.py`, pure; `backend/recap_api.py`):
  - `GET /api/recap/accounts` and `GET /api/recap?day&accounts`, owner-only, read on the recap's own pool.
  - A day's fills and orders are cached per account and re-read only when that account's fill count changes.
  - Peak and low with their minutes, gave back = peak − final (0 when the peak isn't above it), won / lost from the
    day's closed round trips, and markers from how the position changed (entry / add / partial / exit).
  - An exit reason is shown only when the stored order already carries one: an engine square-off, a manual SL or
    target, or an ORB / ORB Quick / Trending OI tag.
- **Out of v1:** Strategy Builder's options strategies, which use a different engine (`op_` tables).

## Consequences
- **Algo code untouched.** The only change outside the new modules is additions in `main.py` and `schema.sql`. The
  golden tests of classic Trending OI, OI Breakout, ORB and ORB Quick, and all algo test suites, are unchanged.
- **Data volume:** about 376 rows per active account per day (≈ 3,800 for 10 accounts). The recorder's 2 connections
  are on top of the shared 10 + Tight's 2.
- **Gaps:** a minute when an engine's lock is busy for over 200 ms, or the backend is down, is a gap in that account's
  curve.
