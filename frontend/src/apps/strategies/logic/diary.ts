// The P&L diary (pure), like Dhan's Traders Diary: periods (week Mon–Sun, month, Indian financial year Apr–Mar), the
// snapshot numbers (net realised, best day, trading / traded / in-profit days, streaks), month calendars and totals.
// Dates are IST 'YYYY-MM-DD' strings; arithmetic in UTC on those strings, so the viewer's time zone never shifts a day.
export interface DayRow { date: string; gross: number; charges: number; brokerage: number; net: number; trades: number; fills: number }
export type View = 'week' | 'month' | 'year';

const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAY_MS = 86_400_000;
const ms = (d: string) => Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10));
const iso = (t: number) => new Date(t).toISOString().slice(0, 10);
export const addDays = (d: string, n: number) => iso(ms(d) + n * DAY_MS);
const weekday = (d: string) => (new Date(ms(d)).getUTCDay() + 6) % 7; // 0 Mon .. 6 Sun
const lastOfMonth = (ym: string) => iso(Date.UTC(+ym.slice(0, 4), +ym.slice(5, 7), 0));
export const addMonths = (ym: string, n: number) => {
  const m = +ym.slice(0, 4) * 12 + (+ym.slice(5, 7) - 1) + n;
  return `${Math.floor(m / 12)}-${String((m % 12) + 1).padStart(2, '0')}`;
};

/** Financial year start (2026 = FY 2026-27, 1 Apr 2026 – 31 Mar 2027) of a date or month. */
export const fyOf = (d: string) => (+d.slice(5, 7) >= 4 ? +d.slice(0, 4) : +d.slice(0, 4) - 1);
export const fyLabel = (fy: number) => `FY ${fy} - ${String((fy + 1) % 100).padStart(2, '0')}`;
export const monthLabel = (ym: string) => `${MON[+ym.slice(5, 7) - 1]} ${ym.slice(0, 4)}`;
export const dayLabel = (d: string) => `${+d.slice(8, 10)} ${MON[+d.slice(5, 7) - 1]} ${d.slice(0, 4)}`;
/** The 12 months of a financial year, Apr .. Mar. */
export const fyMonths = (fy: number) => Array.from({ length: 12 }, (_, i) => addMonths(`${fy}-04`, i));

export interface Period { view: View; from: string; to: string; label: string }

/** The period of a view that holds `anchor`. */
export function periodOf(view: View, anchor: string): Period {
  if (view === 'week') {
    const from = addDays(anchor, -weekday(anchor));
    const to = addDays(from, 6);
    const sameMonth = from.slice(0, 7) === to.slice(0, 7);
    return { view, from, to, label: sameMonth ? `${+from.slice(8, 10)} – ${dayLabel(to)}` : `${dayLabel(from)} – ${dayLabel(to)}` };
  }
  if (view === 'month') {
    const ym = anchor.slice(0, 7);
    return { view, from: `${ym}-01`, to: lastOfMonth(ym), label: monthLabel(ym) };
  }
  const fy = fyOf(anchor);
  return { view, from: `${fy}-04-01`, to: `${fy + 1}-03-31`, label: fyLabel(fy) };
}

/** The anchor one period earlier (-1) or later (+1). */
export function shift(view: View, anchor: string, dir: 1 | -1): string {
  if (view === 'week') return addDays(anchor, 7 * dir);
  if (view === 'month') return `${addMonths(anchor.slice(0, 7), dir)}-01`;
  return `${fyOf(anchor) + dir}-04-01`;
}

/** Market days (Mon–Fri, not an NSE holiday) from..to, up to today. */
export function tradingDays(from: string, to: string, holidays: string[], today: string): number {
  const off = new Set(holidays);
  let n = 0;
  for (let d = from; d <= to && d <= today; d = addDays(d, 1)) if (weekday(d) < 5 && !off.has(d)) n++;
  return n;
}

export interface Snapshot {
  net: number; gross: number; charges: number; brokerage: number; trades: number; fills: number;
  tradingDays: number; tradedOn: number; inProfit: number;
  best: { date: string; net: number } | null; // the most profitable day of the period
  winningStreak: number; // longest run of in-profit traded days in the period
  currentStreak: number; // the run ending on the latest traded day: +n wins, −n losses
}

const traded = (r: DayRow) => r.fills > 0 || r.trades > 0 || r.gross !== 0;

export function snapshot(rows: DayRow[], p: Pick<Period, 'from' | 'to'>, holidays: string[], today: string): Snapshot {
  const days = rows.filter((r) => r.date >= p.from && r.date <= p.to && traded(r)).sort((a, b) => a.date.localeCompare(b.date));
  const sum = (k: keyof DayRow) => Math.round(days.reduce((s, r) => s + (r[k] as number), 0) * 100) / 100;
  let run = 0, longest = 0;
  for (const r of days) { run = r.net > 0 ? run + 1 : 0; longest = Math.max(longest, run); }
  let current = 0;
  for (let i = days.length - 1; i >= 0; i--) {
    const s = Math.sign(days[i].net);
    if (s === 0 || (current !== 0 && Math.sign(current) !== s)) break;
    current += s;
  }
  const best = days.reduce<DayRow | null>((b, r) => (r.net > 0 && (!b || r.net > b.net) ? r : b), null);
  return {
    net: sum('net'), gross: sum('gross'), charges: sum('charges'), brokerage: sum('brokerage'), trades: sum('trades'), fills: sum('fills'),
    tradingDays: tradingDays(p.from, p.to, holidays, today), tradedOn: days.length, inProfit: days.filter((r) => r.net > 0).length,
    best: best && { date: best.date, net: best.net }, winningStreak: longest, currentStreak: current,
  };
}

/** The most profitable day ever. */
export const bestEver = (rows: DayRow[]) =>
  rows.reduce<{ date: string; net: number } | null>((b, r) => (r.net > 0 && (!b || r.net > b.net) ? { date: r.date, net: r.net } : b), null);

/** A month's calendar: weeks of 7 cells, Monday first; null outside the month. */
export function monthWeeks(ym: string): (string | null)[][] {
  const first = `${ym}-01`;
  const last = lastOfMonth(ym);
  const weeks: (string | null)[][] = [];
  let week: (string | null)[] = Array(weekday(first)).fill(null);
  for (let d = first; d <= last; d = addDays(d, 1)) {
    week.push(d);
    if (week.length === 7) { weeks.push(week); week = []; }
  }
  if (week.length) weeks.push([...week, ...Array(7 - week.length).fill(null)]);
  return weeks;
}

/** The four months shown together (Apr–Jul, Aug–Nov, Dec–Mar of the financial year), as Dhan does. */
export function monthWindow(ym: string): string[] {
  const fy = fyOf(`${ym}-01`);
  const i = fyMonths(fy).indexOf(ym);
  return fyMonths(fy).slice(Math.floor(i / 4) * 4, Math.floor(i / 4) * 4 + 4);
}

export type Shade = 'none' | 'off' | 'future' | 'flat' | 'up-1' | 'up-2' | 'up-3' | 'up-4' | 'down-1' | 'down-2' | 'down-3' | 'down-4';

/** A day box's colour: profit / loss in four steps of the biggest day in view, or no trade / holiday / future. */
export function shade(d: string, row: DayRow | undefined, maxAbs: number, holidays: Set<string>, today: string): Shade {
  if (d > today) return 'future';
  if (row && traded(row)) {
    if (!row.net || !maxAbs) return 'flat';
    const n = Math.min(4, Math.max(1, Math.ceil((Math.abs(row.net) / maxAbs) * 4)));
    return `${row.net > 0 ? 'up' : 'down'}-${n}` as Shade;
  }
  return weekday(d) >= 5 || holidays.has(d) ? 'off' : 'none';
}

export const isWeekend = (d: string) => weekday(d) >= 5;

/** Net of a month (or any from..to). */
export const totalNet = (rows: DayRow[], from: string, to: string) =>
  Math.round(rows.filter((r) => r.date >= from && r.date <= to).reduce((s, r) => s + r.net, 0) * 100) / 100;
export const monthRange = (ym: string) => ({ from: `${ym}-01`, to: lastOfMonth(ym) });
