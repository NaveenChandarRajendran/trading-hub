// Growth Plan pages (pure): routes, the method summary and explainer, card and tile numbers, chart series and
// sparkline points. Everything is read from plan.ts (projection) and tracker.ts (plan vs actual): nothing is
// calculated differently here.
import { pct2 } from '../../../shared/money';
import type { Plan, TrackerData } from './api';
import { MAX_YEARS, monthlyRate, projection, yearlyOf, type Method } from './plan';
import { track, type Standing, type TrackMonth } from './tracker';

// ---------------------------------------------------------------- routes (#/growth-plan/...)
export type PlanRoute =
  | { kind: 'home'; drawer: null | 'new' }
  | { kind: 'detail'; id: number; drawer: null | 'edit' }
  | { kind: 'redirect'; to: string };

export const HOME = '/growth-plan';
export const planPath = (id: number, edit = false) => `${HOME}/${id}${edit ? '/edit' : ''}`;

/** The page for a pathname under /growth-plan; anything unknown goes back to the home. */
export function resolvePlanPath(pathname: string): PlanRoute {
  const rest = pathname.replace(/^\/growth-plan\/?/, '').replace(/\/+$/, '');
  if (!rest) return { kind: 'home', drawer: null };
  if (rest === 'new') return { kind: 'home', drawer: 'new' };
  const m = /^(\d+)(\/edit)?$/.exec(rest);
  if (m) return { kind: 'detail', id: Number(m[1]), drawer: m[2] ? 'edit' : null };
  return { kind: 'redirect', to: HOME };
}

// ---------------------------------------------------------------- text
/** "24% a year · compounded (1.81%/month)". */
export const methodSummary = (p: Pick<Plan, 'yearlyPct' | 'method'>) =>
  `${+p.yearlyPct.toFixed(2)}% a year · ${p.method} (${pct2(monthlyRate(p.yearlyPct, p.method))}/month)`;

/** "Compounded 1.81%/month → exactly 24% a year · Simple 2.00%/month → 26.82% a year". */
export function explainer(yearlyPct: number): string {
  if (!(yearlyPct > 0)) return '';
  const c = monthlyRate(yearlyPct, 'compounded');
  const s = monthlyRate(yearlyPct, 'simple');
  return `Compounded ${pct2(c)}/month → exactly ${+yearlyPct.toFixed(2)}% a year · Simple ${pct2(s)}/month → ${pct2(yearlyOf(s))} a year`;
}

export const STANDING_LABEL: Record<Standing, string> = { ahead: 'Ahead', 'on track': 'On track', behind: 'Behind' };

// ---------------------------------------------------------------- tracking a strategy
export type Tracked = ReturnType<typeof track>;

/** plan vs actual for a strategy's tracker data (null when the plan isn't applied to it). */
export function trackOf(data: TrackerData | null, factor: number): Tracked | null {
  if (!data?.plan || !data.mapping) return null;
  return track({ initialCapital: data.mapping.initialCapital, yearlyPct: data.plan.yearlyPct, method: data.plan.method,
    startMonth: data.plan.startMonth, years: data.plan.years, days: data.days, flows: data.flows, today: data.today, onTrackFactor: factor });
}

/** The year that holds today (else the first one, before the plan starts; else the last one). */
export function currentYear(t: Tracked) {
  const y = t.current ? t.years[t.current.year - 1] : t.months[0].when === 'future' ? t.years[0] : t.years[t.years.length - 1];
  return y;
}

/** Card / tile numbers. */
export function summaryOf(t: Tracked) {
  const y = currentYear(t);
  const m = t.current;
  const done = y.months.filter((x) => x.when === 'past');
  const actualYtd = done.reduce((s, x) => s + x.net, 0);
  const planYtd = done.reduce((s, x) => s + (x.planEnd - x.planStart - x.flows), 0);
  return {
    standing: y.standing,
    thisMonth: m && m.pct != null ? { actualPct: m.pct, targetPct: m.rate, actual: m.net, target: m.target,
      progress: Math.max(0, Math.min(1, m.rate > 0 ? m.pct / m.rate : 0)), month: m.month } : null,
    ytd: { actual: actualYtd, plan: planYtd, months: done.length },
    capital: { actual: y.actualNow, plan: y.planNow, gap: y.actualNow - y.planNow },
    catchUp: y.catchUp,
    year: y.year,
  };
}

// ---------------------------------------------------------------- chart series
export interface Point { time: string; value: number } // time: 'YYYY-MM-DD' (the 1st of the month after = month end)
export interface Series { plan: Point[]; actual: Point[]; nowIndex: number } // nowIndex: first future point in plan

const monthEnd = (ym: string) => {
  const y = +ym.slice(0, 4), m = +ym.slice(5, 7);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return `${ym}-${String(last).padStart(2, '0')}`;
};

/** Plan capital (month ends, with the strategy's cash flows) vs actual capital, by month or by plan year. Without a
 *  strategy: the plan alone from the projection. */
export function chartSeries(plan: Pick<Plan, 'initialCapital' | 'yearlyPct' | 'method' | 'startMonth' | 'years'>, t: Tracked | null,
  mode: 'months' | 'years'): Series {
  const months: Pick<TrackMonth, 'month' | 'planEnd' | 'end' | 'when'>[] = t ? t.months
    : projection(plan.initialCapital, plan.yearlyPct, plan.method as Method, plan.startMonth, plan.years).months
      .map((m) => ({ month: m.month, planEnd: m.end, end: 0, when: 'future' as const }));
  const pick = mode === 'months' ? months : months.filter((_, i) => i % 12 === 11);
  const planPts = pick.map((m) => ({ time: monthEnd(m.month), value: Math.round(m.planEnd) }));
  const actual = t ? pick.filter((m) => m.when !== 'future').map((m) => ({ time: monthEnd(m.month), value: Math.round(m.end) })) : [];
  const firstFuture = pick.findIndex((m) => m.when === 'future');
  return { plan: planPts, actual, nowIndex: firstFuture < 0 ? pick.length : firstFuture };
}

/** SVG points for a sparkline of one or two series on the same scale (w × h, y up). */
export function sparkPoints(series: number[][], w = 120, h = 32): string[] {
  const all = series.flat();
  if (!all.length) return series.map(() => '');
  const lo = Math.min(...all), hi = Math.max(...all);
  const n = Math.max(...series.map((s) => s.length));
  const x = (i: number) => (n <= 1 ? 0 : (i / (n - 1)) * w);
  const y = (v: number) => (hi === lo ? h / 2 : h - ((v - lo) / (hi - lo)) * h);
  return series.map((s) => s.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' '));
}

/** The drawer's preview: month-end plan capital for 5 years and the end capital. */
export function preview(capital: number, yearlyPct: number, method: Method, startMonth: string) {
  if (!(capital > 0) || !(yearlyPct > 0) || !/^\d{4}-\d{2}$/.test(startMonth)) return null;
  const p = projection(capital, yearlyPct, method, startMonth, 5);
  return { values: [capital, ...p.months.map((m) => m.end)], end: p.months[p.months.length - 1].end, monthly: p.monthly };
}

export const canAddYears = (years: number) => years + 5 <= MAX_YEARS;

/** Inline validation of the drawer's fields: { field: message } (empty = OK). */
export function validate(f: { name: string; yearlyPct: string; capital: number; startMonth: string }): Record<string, string> {
  const e: Record<string, string> = {};
  const name = f.name.trim();
  if (!name) e.name = 'Give the plan a name.';
  else if (name.length > 60) e.name = 'At most 60 characters.';
  const y = Number(f.yearlyPct);
  if (f.yearlyPct.trim() === '' || !Number.isFinite(y) || y < 0.1 || y > 500) e.yearlyPct = 'A yearly target from 0.1 % to 500 %.';
  if (!(f.capital >= 10000 && f.capital <= 1e8)) e.capital = 'Initial capital from ₹10,000 to ₹10 Cr.';
  if (!/^\d{4}-\d{2}$/.test(f.startMonth)) e.startMonth = 'Pick the start month.';
  return e;
}
