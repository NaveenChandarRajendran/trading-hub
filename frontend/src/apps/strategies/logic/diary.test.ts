import { describe, expect, it } from 'vitest';
import {
  bestEver, fyLabel, fyMonths, fyOf, monthWeeks, monthWindow, periodOf, shade, shift, snapshot, totalNet, tradingDays, type DayRow,
} from './diary';

const row = (date: string, net: number, trades = 1): DayRow => ({ date, gross: net + 40, charges: 40, brokerage: 20, net, trades, fills: 2 * trades });
const HOL = ['2026-12-25'];

describe('periods', () => {
  it('week Mon–Sun, month, financial year', () => {
    expect(periodOf('week', '2026-12-03')).toEqual({ view: 'week', from: '2026-11-30', to: '2026-12-06', label: '30 Nov 2026 – 6 Dec 2026' });
    expect(periodOf('week', '2026-12-09').label).toBe('7 – 13 Dec 2026');
    expect(periodOf('month', '2026-02-14')).toEqual({ view: 'month', from: '2026-02-01', to: '2026-02-28', label: 'Feb 2026' });
    expect(periodOf('year', '2027-01-10')).toEqual({ view: 'year', from: '2026-04-01', to: '2027-03-31', label: 'FY 2026 - 27' });
  });
  it('shift by one period', () => {
    expect(shift('week', '2026-12-03', 1)).toBe('2026-12-10');
    expect(shift('month', '2026-12-15', 1)).toBe('2027-01-01');
    expect(shift('month', '2026-01-15', -1)).toBe('2025-12-01');
    expect(shift('year', '2026-12-15', -1)).toBe('2025-04-01');
  });
  it('financial years', () => {
    expect(fyOf('2027-03-31')).toBe(2026);
    expect(fyOf('2026-04-01')).toBe(2026);
    expect(fyLabel(2026)).toBe('FY 2026 - 27');
    expect(fyMonths(2026)[0]).toBe('2026-04');
    expect(fyMonths(2026)[11]).toBe('2027-03');
    expect(monthWindow('2026-12')).toEqual(['2026-12', '2027-01', '2027-02', '2027-03']); // as on Dhan
    expect(monthWindow('2026-05')).toEqual(['2026-04', '2026-05', '2026-06', '2026-07']);
  });
});

describe('snapshot', () => {
  const rows = [row('2026-11-28', 900), row('2026-12-01', 500), row('2026-12-02', 300), row('2026-12-03', -200),
    row('2026-12-04', 800), row('2026-12-07', 650), row('2026-12-08', 1240), row('2026-12-09', -150), row('2026-12-10', -90)];
  it('Dhan numbers for a month', () => {
    const s = snapshot(rows, periodOf('month', '2026-12-10'), HOL, '2026-12-10');
    expect([s.net, s.tradedOn, s.inProfit, s.winningStreak, s.currentStreak]).toEqual([3050, 8, 5, 3, -2]);
    expect(s.best).toEqual({ date: '2026-12-08', net: 1240 });
    expect(s.tradingDays).toBe(8); // 1–10 Dec, weekdays up to today
    expect([s.charges, s.brokerage, s.trades, s.fills]).toEqual([320, 160, 8, 16]);
    expect(s.gross).toBe(3370);
  });
  it('streaks end at the latest traded day; an empty period is all zero', () => {
    expect(snapshot(rows.slice(0, 3), { from: '2026-11-01', to: '2026-12-31' }, HOL, '2026-12-31').currentStreak).toBe(3);
    const empty = snapshot([], periodOf('month', '2026-12-01'), HOL, '2026-12-31');
    expect([empty.net, empty.tradedOn, empty.winningStreak, empty.currentStreak, empty.best]).toEqual([0, 0, 0, 0, null]);
    expect(empty.tradingDays).toBe(22); // December 2026 weekdays (23) less Christmas
  });
  it('best ever and totals', () => {
    expect(bestEver(rows)).toEqual({ date: '2026-12-08', net: 1240 });
    expect(totalNet(rows, '2026-12-01', '2026-12-31')).toBe(3050);
  });
  it('trading days skip weekends, holidays and the future', () => {
    expect(tradingDays('2026-12-21', '2026-12-31', HOL, '2026-12-31')).toBe(8);
    expect(tradingDays('2026-12-21', '2026-12-31', HOL, '2026-12-22')).toBe(2);
  });
});

describe('calendar', () => {
  it('Dec 2026 starts on a Tuesday (Monday first)', () => {
    const w = monthWeeks('2026-12');
    expect(w[0]).toEqual([null, '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06']);
    expect(w.length).toBe(5);
    expect(w[4].filter(Boolean).at(-1)).toBe('2026-12-31');
  });
  it('day shades', () => {
    const hol = new Set(HOL);
    expect(shade('2026-12-08', row('2026-12-08', 1240), 1240, hol, '2026-12-10')).toBe('up-4');
    expect(shade('2026-12-09', row('2026-12-09', -150), 1240, hol, '2026-12-10')).toBe('down-1');
    expect(shade('2026-12-11', undefined, 1240, hol, '2026-12-10')).toBe('future');
    expect(shade('2026-12-05', undefined, 1240, hol, '2026-12-10')).toBe('off'); // Saturday
    expect(shade('2026-12-02', undefined, 1240, hol, '2026-12-10')).toBe('none');
  });
});
