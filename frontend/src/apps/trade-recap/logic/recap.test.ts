// Trade Recap helpers on a real response (backend RecapService over the 14-Dec PE trade with the 26000 PE's 1-minute
// prices, a 3-minute restart gap at 11:40-11:42): final 10,903.75 = (238.15 − 130) × 65 + (189.60 − 130) × 65.
import { describe, expect, it } from 'vitest';
import type { RecapDay } from './api';
import fixture from './__fixtures__/recap-2026-12-14.json';
import {
  chartMarkers, chartTime, emptyReason, gaps, istHm, lineData, minutes, nextPollMs, pageStatus, parseParams, tradeRows,
} from './recap';

const d = fixture as unknown as RecapDay;
const acc = d.accounts[0];
const ist = (day: string, hm: string, s = 0) => new Date(`${day}T${hm}:${String(s).padStart(2, '0')}+05:30`);

describe('the 14-Dec response', () => {
  it('carries the backend numbers', () => {
    expect(acc.final).toBe(10903.75);
    expect(acc.peak).toEqual({ t: '12:16', net: 13565.5 });
    expect(acc.gaveBack).toBe(2661.75);
    expect([acc.won, acc.lost]).toEqual([1, 0]);
  });

  it('chart data: IST minutes as UTC times, the restart gap stays a gap', () => {
    const data = lineData(d.day, acc.points);
    expect(data).toHaveLength(376); // 09:15 … 15:30
    expect(data[0]).toEqual({ time: Date.UTC(2026, 11, 14, 9, 15) / 1000, value: 0 });
    const gap = data.filter((p) => p.value === undefined).map((p) => new Date(p.time * 1000).toISOString().slice(11, 16));
    expect(gap).toEqual(['11:40', '11:41', '11:42']);
    expect(gaps(acc.points)).toBe(3);
  });

  it('markers: ▲ entry, ● partial, ▼ exit', () => {
    const m = chartMarkers(d.day, acc.markers);
    expect(m.map((x) => [x.shape, x.tone, x.text])).toEqual([['arrowUp', 'up', 'Entry'], ['circle', 'warn', 'Partial'], ['arrowDown', 'down', 'Exit']]);
    expect(m[0].time).toBe(chartTime('2026-12-14', '10:18'));
  });

  it('trades CSV rows', () => {
    expect(tradeRows(acc.trades)).toEqual([['10:18', '12:33', 'NIFTY 26000 PE', 130, 130, 213.88, 10903.75, 0, 10903.75, 'Supertrend trail']]);
  });
});

describe('status, empty states, polling, params', () => {
  it('past day, market closed, live and stale', () => {
    expect(pageStatus({ ...d, today: '2026-12-15' }, ist('2026-12-15', '10:00'))).toEqual({ kind: 'past', text: '14 Dec 2026' });
    const today = { ...d, today: d.day, live: false };
    expect(pageStatus(today, ist('2026-12-14', '16:00'))).toEqual({ kind: 'closed', text: 'Market closed' });
    expect(pageStatus(today, ist('2026-12-14', '09:05'))).toEqual({ kind: 'closed', text: 'Opens 09:15 IST' });
    const live = { ...d, today: d.day, live: true, accounts: [{ ...acc, points: acc.points.filter((p) => p.t <= '11:05') }] };
    expect(pageStatus(live, ist('2026-12-14', '11:06', 5))).toEqual({ kind: 'live', text: 'Live · 11:05 IST' });
    expect(pageStatus(live, ist('2026-12-14', '11:09', 5))).toEqual({ kind: 'stale', text: 'Stale · 4m' });
  });

  it('why a curve is empty', () => {
    expect(emptyReason({ ...d, day: '2026-12-01' }, undefined, ist('2026-12-14', '16:00'))).toBe('No data for this day: recording started 14 Dec 2026.');
    expect(emptyReason({ ...d, today: d.day }, undefined, ist('2026-12-14', '09:00'))).toBe('Recording starts at 09:15 IST.');
    expect(emptyReason({ ...d, day: '2026-12-16', today: '2026-12-15' }, { ...acc, points: [] }, ist('2026-12-15', '16:00')))
      .toBe('No recording for this account on this day (it was not active).');
  });

  it('polls at hh:mm:05', () => {
    expect(nextPollMs(new Date('2026-12-14T10:00:00Z'))).toBe(5000);
    expect(nextPollMs(new Date('2026-12-14T10:00:06Z'))).toBe(59000);
    expect(istHm(new Date('2026-12-14T04:48:00Z'))).toBe('10:18');
  });

  it('url params', () => {
    expect(parseParams('?day=2026-12-14&accounts=12,17,x&mock=day')).toEqual({ day: '2026-12-14', accounts: [12, 17], strategy: null, mock: 'day' });
    expect(parseParams('?day=14-12-2026&strategy=Trending%20OI%20Algo')).toEqual({ day: null, accounts: [], strategy: 'Trending OI Algo', mock: null });
    expect(minutes('15:28')).toEqual(['15:28', '15:29', '15:30']);
  });
});
