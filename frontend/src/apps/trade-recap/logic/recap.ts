// Trade Recap: pure helpers (no React, no fetch). The maths (net, peak, low, gave back, won / lost, markers) is done by
// the backend (backend/recap.py); here: chart data in IST, gaps, markers, the page status, empty-state text, polling,
// URL params and the trades CSV.
import type { RecapAccount, RecapDay, RecapMarker, RecapPoint, RecapTrade } from './api';

export const FIRST = '09:15';
export const LAST = '15:30';
export const POLL_SECOND = 5; // the recorder writes at hh:mm:03; the page reads at hh:mm:05

/** IST wall-clock minute → a chart time. Lightweight-charts shows times in UTC, so the IST clock is stored as if it
 *  were UTC: the axis then reads 09:15 … 15:30 exactly as in India. */
export function chartTime(day: string, t: string): number {
  const [y, m, d] = day.split('-').map(Number);
  const [h, mi] = t.split(':').map(Number);
  return Date.UTC(y, m - 1, d, h, mi) / 1000;
}

export function minutes(from = FIRST, to = LAST): string[] {
  const out: string[] = [];
  let [h, m] = from.split(':').map(Number);
  const [th, tm] = to.split(':').map(Number);
  while (h < th || (h === th && m <= tm)) {
    out.push(`${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`);
    m += 1;
    if (m === 60) { h += 1; m = 0; }
  }
  return out;
}

export type LinePoint = { time: number; value?: number };

/** Points → chart data from the first to the last recorded minute; a missing minute is a whitespace point (a gap in
 *  the line, never interpolated). */
export function lineData(day: string, points: RecapPoint[]): LinePoint[] {
  if (!points.length) return [];
  const by = new Map(points.map((p) => [p.t, p.net]));
  return minutes(points[0].t, points[points.length - 1].t).map((t) =>
    by.has(t) ? { time: chartTime(day, t), value: by.get(t)! } : { time: chartTime(day, t) });
}

/** Recorded minutes missing between the first and last point (restarts, a busy engine). */
export function gaps(points: RecapPoint[]): number {
  if (points.length < 2) return 0;
  return minutes(points[0].t, points[points.length - 1].t).length - points.length;
}

export type MarkerShape = 'arrowUp' | 'arrowDown' | 'circle';
export interface ChartMarker { time: number; position: 'aboveBar' | 'belowBar' | 'inBar'; shape: MarkerShape; tone: 'up' | 'down' | 'warn'; text: string }

const SHAPE: Record<RecapMarker['kind'], Pick<ChartMarker, 'position' | 'shape' | 'tone'>> = {
  entry: { position: 'belowBar', shape: 'arrowUp', tone: 'up' },
  add: { position: 'belowBar', shape: 'arrowUp', tone: 'up' },
  partial: { position: 'inBar', shape: 'circle', tone: 'warn' },
  exit: { position: 'aboveBar', shape: 'arrowDown', tone: 'down' },
};
const SHORT: Record<RecapMarker['kind'], string> = { entry: 'Entry', add: 'Add', partial: 'Partial', exit: 'Exit' };

/** The account's markers on the chart: ▲ entry / add, ● partial, ▼ exit, ordered by time (one per fill). */
export function chartMarkers(day: string, markers: RecapMarker[]): ChartMarker[] {
  return markers
    .map((m) => ({ time: chartTime(day, m.t), ...SHAPE[m.kind], text: SHORT[m.kind] }))
    .sort((a, b) => a.time - b.time);
}

export type PageStatus =
  | { kind: 'live'; text: string } | { kind: 'stale'; text: string }
  | { kind: 'closed'; text: string } | { kind: 'past'; text: string };

/** Live while the day is today and the market is open; stale when the newest recorded minute is over 2 minutes old
 *  (2 × the refresh); market closed after 15:30 or on a holiday / weekend; past days show their date. */
export function pageStatus(d: RecapDay, now: Date): PageStatus {
  if (d.day !== d.today) return { kind: 'past', text: longDay(d.day) };
  if (!d.live) return { kind: 'closed', text: istHm(now) < FIRST ? 'Opens 09:15 IST' : 'Market closed' };
  const last = d.accounts.flatMap((a) => (a.points.length ? [a.points[a.points.length - 1].t] : [])).sort().pop();
  const nowHm = istHm(now);
  const lag = last ? minuteIndex(nowHm) - minuteIndex(last) : 0;
  if (last && lag > 2) return { kind: 'stale', text: `Stale · ${lag}m` };
  return { kind: 'live', text: `Live · ${last ?? nowHm} IST` };
}

const minuteIndex = (t: string) => { const [h, m] = t.split(':').map(Number); return h * 60 + m; };

export function istHm(now: Date): string {
  return now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' });
}

export function istDay(now: Date): string {
  return now.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' });
}

export function longDay(day: string): string {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC' });
}

/** Why there is no curve: before the first recorded day, before 09:15 today, or no recording for that account/day. */
export function emptyReason(d: RecapDay, account: RecapAccount | undefined, now: Date): string {
  if (d.recordingSince && d.day < d.recordingSince) return `No data for this day: recording started ${longDay(d.recordingSince)}.`;
  if (!d.recordingSince && d.day !== d.today) return 'No data for this day: recording has not started yet.';
  if (d.day === d.today && istHm(now) < FIRST) return 'Recording starts at 09:15 IST.';
  if (d.day === d.today && !account?.points.length) return 'Recording starts at 09:15 IST. Nothing recorded for this account yet today.';
  return 'No recording for this account on this day (it was not active).';
}

/** Milliseconds until the next hh:mm:05 (the page refreshes once a minute, after the recorder's write). */
export function nextPollMs(now: Date): number {
  const next = new Date(now.getTime());
  next.setSeconds(POLL_SECOND, 0);
  if (next.getTime() <= now.getTime()) next.setMinutes(next.getMinutes() + 1);
  return next.getTime() - now.getTime();
}

export interface RecapParams { day: string | null; accounts: number[]; strategy: string | null; mock: string | null }

/** ?day=2026-12-14&accounts=12,17 | &strategy=Trending%20OI%20Algo | &mock=day */
export function parseParams(search: string): RecapParams {
  const q = new URLSearchParams(search);
  const day = q.get('day');
  return {
    day: day && /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null,
    accounts: (q.get('accounts') ?? '').split(',').map((x) => Number(x)).filter((x) => Number.isInteger(x) && x > 0),
    strategy: q.get('strategy'),
    mock: q.get('mock'),
  };
}

export const TRADE_HEADER = ['Entry', 'Exit', 'Contract', 'Qty', 'Avg in', 'Avg out', 'Gross', 'Charges', 'Net', 'Reason'];

export function tradeRows(trades: RecapTrade[]): (string | number)[][] {
  return trades.map((t) => [t.entry, t.exit ?? 'open', t.name, t.qty, t.avgIn ?? '', t.avgOut ?? '', t.gross, t.charges, t.net, t.reason]);
}
