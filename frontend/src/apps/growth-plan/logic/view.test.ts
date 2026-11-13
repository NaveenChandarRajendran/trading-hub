import { describe, expect, it } from 'vitest';
import type { Plan, TrackerData } from './api';
import { projection } from './plan';
import { chartSeries, explainer, methodSummary, preview, resolvePlanPath, sparkPoints, summaryOf, trackOf, validate } from './view';

const PLAN: Plan = { id: 7, name: 'Retire by 50', yearlyPct: 24, method: 'compounded', initialCapital: 500000, startMonth: '2026-04',
  years: 5, createdAt: '2026-04-01T09:00:00+05:30', archivedAt: null };
const DATA: TrackerData = {
  strategy: { id: 3, name: 'IC Monthly Delta', capital: 500000, kind: 'manual' }, plan: PLAN,
  mapping: { id: 1, strategyId: 3, planId: 7, initialCapital: 500000, appliedAt: '2026-04-01T09:00:00+05:30', endedAt: null },
  history: [], flows: [], unrealized: 0, today: '2026-11-13',
  days: [{ date: '2026-04-10', net: 10000 }, { date: '2026-05-12', net: 9000 }, { date: '2026-06-15', net: -4000 },
    { date: '2026-07-10', net: 12000 }, { date: '2026-08-10', net: 9500 }, { date: '2026-09-10', net: 9800 },
    { date: '2026-10-10', net: 10200 }, { date: '2026-11-05', net: 6000 }],
};

describe('routes', () => {
  it('home, new, detail, edit; anything else redirects home', () => {
    expect(resolvePlanPath('/growth-plan')).toEqual({ kind: 'home', drawer: null });
    expect(resolvePlanPath('/growth-plan/')).toEqual({ kind: 'home', drawer: null });
    expect(resolvePlanPath('/growth-plan/new')).toEqual({ kind: 'home', drawer: 'new' });
    expect(resolvePlanPath('/growth-plan/12')).toEqual({ kind: 'detail', id: 12, drawer: null });
    expect(resolvePlanPath('/growth-plan/12/edit')).toEqual({ kind: 'detail', id: 12, drawer: 'edit' });
    expect(resolvePlanPath('/growth-plan/plans/old')).toEqual({ kind: 'redirect', to: '/growth-plan' });
    expect(resolvePlanPath('/growth-plan/abc')).toEqual({ kind: 'redirect', to: '/growth-plan' });
  });
});

describe('text', () => {
  it('method summary and the explainer from the entered target', () => {
    expect(methodSummary(PLAN)).toBe('24% a year · compounded (1.81%/month)');
    expect(methodSummary({ yearlyPct: 24, method: 'simple' })).toBe('24% a year · simple (2.00%/month)');
    expect(explainer(24)).toBe('Compounded 1.81%/month → exactly 24% a year · Simple 2.00%/month → 26.82% a year');
    expect(explainer(0)).toBe('');
  });
});

describe('chart data = plan vs actual for the strategy', () => {
  const t = trackOf(DATA, 0.5)!;
  it('months: plan capital every month end, actual up to this month, future starts in December', () => {
    const s = chartSeries(PLAN, t, 'months');
    expect(s.plan.length).toBe(60);
    expect(s.plan[0]).toEqual({ time: '2026-04-30', value: Math.round(t.months[0].planEnd) });
    expect(s.actual.map((p) => p.time)).toEqual(['2026-04-30', '2026-05-31', '2026-06-30', '2026-07-31', '2026-08-31', '2026-09-30', '2026-10-31', '2026-11-30']);
    expect(s.actual[0].value).toBe(510000);
    expect(s.actual[7].value).toBe(500000 + 10000 + 9000 - 4000 + 12000 + 9500 + 9800 + 10200 + 6000);
    expect(s.nowIndex).toBe(8);
  });
  it('years: one point per plan-year end; the first year is still running, so no actual yet', () => {
    const s = chartSeries(PLAN, t, 'years');
    expect(s.plan.map((p) => p.time)).toEqual(['2027-03-31', '2028-03-31', '2029-03-31', '2030-03-31', '2031-03-31']);
    expect(s.actual).toEqual([]);
    expect(s.nowIndex).toBe(0);
  });
  it('without a strategy: the plan alone, from the projection', () => {
    const s = chartSeries(PLAN, null, 'months');
    expect(s.plan[59].value).toBe(Math.round(projection(500000, 24, 'compounded', '2026-04', 5).months[59].end));
    expect(s.actual).toEqual([]);
  });
});

describe('card and tile numbers', () => {
  it('this month, year to date (completed months), capital now and status', () => {
    const t = trackOf(DATA, 0.5)!;
    const s = summaryOf(t);
    expect(s.thisMonth!.month).toBe('2026-11');
    expect(s.thisMonth!.targetPct).toBeCloseTo(0.0181, 4);
    expect(s.ytd).toEqual({ actual: 56500, plan: expect.any(Number), months: 7 });
    expect(s.capital.actual).toBe(562500); // every net up to today, this month included (as the tracker counts it)
    expect(['ahead', 'on track', 'behind']).toContain(s.standing);
    expect(s.thisMonth!.progress).toBeGreaterThan(0);
    expect(s.thisMonth!.progress).toBeLessThanOrEqual(1);
  });
  it('the status follows the per-user factor', () => {
    const tight = summaryOf(trackOf(DATA, 0.05)!).standing;
    const wide = summaryOf(trackOf(DATA, 3)!).standing;
    expect(wide).toBe('on track');
    expect(tight).not.toBe('on track');
  });
});

describe('drawer', () => {
  it('preview: 5 years of month ends and the end capital', () => {
    const p = preview(100000, 24, 'compounded', '2026-12')!;
    expect(p.values.length).toBe(61);
    expect(Math.round(p.end)).toBe(293163); // 1.24^5
    expect(preview(0, 24, 'compounded', '2026-12')).toBeNull();
  });
  it('inline validation', () => {
    expect(validate({ name: ' ', yearlyPct: '24', capital: 100000, startMonth: '2026-12' })).toEqual({ name: 'Give the plan a name.' });
    expect(validate({ name: 'x', yearlyPct: '0', capital: 5000, startMonth: '' })).toEqual({
      yearlyPct: 'A yearly target from 0.1 % to 500 %.', capital: 'Initial capital from ₹10,000 to ₹10 Cr.', startMonth: 'Pick the start month.' });
    expect(validate({ name: 'Retire', yearlyPct: '24', capital: 500000, startMonth: '2026-12' })).toEqual({});
  });
  it('sparkline points share one scale', () => {
    const [a, b] = sparkPoints([[100, 200, 300], [100, 150]], 100, 20);
    expect(a).toBe('0.0,20.0 50.0,10.0 100.0,0.0');
    expect(b).toBe('0.0,20.0 50.0,15.0');
  });
});
