// One plan: header (summary, strategy switcher when linked to several, ⋯ Change strategy / Edit / Duplicate / Archive /
// Delete), tiles (this month, year to date, capital now, status with its rule, needed per month), the plan vs actual
// chart, the month grid and the projection. Numbers: logic/tracker.ts + logic/view.ts.
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ApiError } from '../../shared/api';
import { pct2, rupeesCompact, rupeesWhole } from '../../shared/money';
import type { Strategy } from '../../shared/strategy/api';
import { Alert, Dialog, EmptyState, Menu, Pill, Popover, PopoverClose, Segmented, Tip } from '../../shared/ui';
import { planApi, type Plan } from './logic/api';
import { monthLabel } from './logic/plan';
import { HOME, chartSeries, methodSummary, planPath, summaryOf, trackOf } from './logic/view';
import { CatchUpText, MonthGrid, MonthLegend } from './MonthGrid';
import { StandingPill } from './PlanCard';
import { PlanChart } from './PlanChart';
import { ProjectionTable } from './ProjectionTable';
import { usePlanFactor, useTrackers } from './usePlans';

const VIEWS = [{ value: 'months', label: 'Months' }, { value: 'years', label: 'Years' }] as const;

export function PlanDetail({ plan, strategies, onChanged, onEdit, message }: {
  plan: Plan;
  strategies: Strategy[];
  onChanged: (p: Plan | null, msg?: string) => void; // null = deleted
  onEdit: () => void;
  message: string;
}) {
  const go = useNavigate();
  const { factor, save: saveFactor } = usePlanFactor();
  const linked = plan.appliedTo ?? [];
  const [sel, setSel] = useState<number | null>(linked[0]?.id ?? null);
  useEffect(() => { if (!linked.some((s) => s.id === sel)) setSel(linked[0]?.id ?? null); }, [plan]); // eslint-disable-line react-hooks/exhaustive-deps
  const [version, setVersion] = useState(0);
  const trackers = useTrackers(linked.map((s) => s.id), version);
  const data = sel != null ? trackers[sel] : undefined;
  const t = data && data !== 'error' ? trackOf(data, factor) : null;
  const sum = t ? summaryOf(t) : null;
  const [view, setView] = useState<'months' | 'years'>('months');
  const [year, setYear] = useState<number | null>(null);
  const shownYear = year ?? sum?.year ?? 1;
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const archived = !!plan.archivedAt;

  const act = async (fn: () => Promise<Plan | null>, msg: string) => {
    setBusy(true); setErr('');
    try { onChanged(await fn(), msg); setVersion((v) => v + 1); } catch (e) { setErr(e instanceof ApiError ? e.message : 'That failed.'); } finally { setBusy(false); }
  };
  const duplicate = () => act(async () => {
    const p = await planApi.create({ name: `${plan.name} (copy)`.slice(0, 60), yearlyPct: plan.yearlyPct, method: plan.method,
      initialCapital: plan.initialCapital, startMonth: plan.startMonth, years: plan.years });
    go(planPath(p.id));
    return p;
  }, 'Duplicated (not applied to a strategy).');

  const menu = archived
    ? [{ label: 'Unarchive', onSelect: () => act(() => planApi.unarchive(plan.id), 'Unarchived. Apply it to a strategy to track it again.') },
      '-' as const, { label: 'Delete…', onSelect: () => setConfirmDelete(true) }]
    : [{ label: 'Change strategy…', onSelect: () => setChanging(true) }, { label: 'Edit', onSelect: onEdit },
      { label: 'Duplicate', onSelect: () => { void duplicate(); } },
      { label: 'Archive', onSelect: () => act(() => planApi.archive(plan.id).then((r) => r.plan), 'Archived: its strategies stop tracking it.') },
      '-' as const, { label: 'Delete…', onSelect: () => setConfirmDelete(true) }];

  const series = chartSeries(plan, t, view);
  const noStrategy = (
    <EmptyState>
      {archived ? 'Archived plans track nothing.' : 'Not applied to a strategy yet: apply it to see actual capital against the plan.'}
      {!archived && <div className="gp-gap"><button type="button" className="btn primary" onClick={() => setChanging(true)}>Apply to a strategy</button></div>}
    </EmptyState>
  );

  return (
    <div className="ds gp">
      <section className="card gp-detail-head">
        <Link to={HOME} className="gp-back">‹ Plans</Link>
        <div className="gp-title">
          <h2 className="gp-name">{plan.name}</h2>
          {archived && <Pill tone="neutral">Archived</Pill>}
          <span className="muted">{methodSummary(plan)} · from {monthLabel(plan.startMonth)} · start {rupeesCompact(plan.initialCapital)}</span>
        </div>
        <span className="gp-head-end">
          {linked.length > 1 ? (
            <label className="field gp-inline-field">Strategy
              <select value={sel ?? ''} onChange={(e) => { setSel(Number(e.target.value)); setYear(null); }}>
                {linked.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </label>
          ) : linked.length === 1 ? <span className="gp-chip">{linked[0].name}</span> : <span className="gp-chip muted">Not applied</span>}
          <Menu label="Plan actions" trigger={<button type="button" className="btn ghost icon" aria-label="Plan actions">⋯</button>} items={menu} />
        </span>
      </section>
      {(message || err) && <Alert kind={err ? 'error' : 'info'}>{err || message}</Alert>}

      {linked.length === 0 ? null : !t ? (
        <div className="stats gp-tiles">{data === 'error' ? <Alert kind="error">Could not load the strategy's progress.</Alert> : <span className="muted">Loading progress…</span>}</div>
      ) : (
        <div className="stats gp-tiles">
          <div className="stat"><span className="stat-label">This month{sum!.thisMonth ? ` · ${monthLabel(sum!.thisMonth.month)}` : ''}</span>
            {sum!.thisMonth ? <>
              <span className="stat-value"><span className={sum!.thisMonth.actualPct >= sum!.thisMonth.targetPct ? 'up' : sum!.thisMonth.actual < 0 ? 'down' : ''}>
                {rupeesCompact(sum!.thisMonth.actual, true)} · {pct2(sum!.thisMonth.actualPct, true)}</span></span>
              <span className="stat-delta">target {rupeesCompact(sum!.thisMonth.target)} · {pct2(sum!.thisMonth.targetPct)}</span></> : <span className="stat-value muted">Not started</span>}
          </div>
          <div className="stat"><span className="stat-label">Year {sum!.year} to date</span>
            <span className="stat-value"><span className={sum!.ytd.actual >= sum!.ytd.plan ? 'up' : sum!.ytd.actual < 0 ? 'down' : ''}>{rupeesCompact(sum!.ytd.actual, true)}</span></span>
            <span className="stat-delta">plan {rupeesCompact(sum!.ytd.plan, true)} · {sum!.ytd.months} month{sum!.ytd.months === 1 ? '' : 's'} done</span>
          </div>
          <div className="stat"><span className="stat-label">Capital now</span>
            <span className="stat-value">{rupeesCompact(sum!.capital.actual)}</span>
            <span className="stat-delta">plan {rupeesCompact(sum!.capital.plan)}</span>
          </div>
          <div className="stat"><span className="stat-label">Status
            <Popover label="Status rule" trigger={<button type="button" className="btn ghost icon gp-rule-btn" aria-label="Change the status rule">⚙</button>}>
              <FactorForm factor={factor} rate={t.rate} onSave={saveFactor} />
            </Popover></span>
            <span className="stat-value"><StandingPill s={sum!.standing} /></span>
            <span className="stat-delta"><span className={sum!.capital.gap >= 0 ? 'up' : 'down'}>{rupeesCompact(sum!.capital.gap, true)}</span> vs plan · on track within ±{pct2(factor * t.rate)}</span>
          </div>
          <div className="stat"><span className="stat-label">Needed per month</span>
            {sum!.catchUp ? <>
              <Tip text={<div className="gp-catchup"><CatchUpText cu={sum!.catchUp} /></div>}>
                <span className="stat-value" tabIndex={0}>{pct2(sum!.catchUp.spread, true)} <span className="muted gp-small-inline">ⓘ</span></span>
              </Tip>
              <span className="stat-delta">for the {sum!.catchUp.monthsLeft} month{sum!.catchUp.monthsLeft > 1 ? 's' : ''} left this year</span></> : <span className="stat-value muted">–</span>}
          </div>
        </div>
      )}

      <section className="card">
        <div className="card-head"><h3 className="card-title">Capital: plan vs actual</h3>
          <span className="gp-chart-legend"><i className="plan" /> plan <i className="future" /> future months <i className="actual" /> actual</span>
          <Segmented label="Chart by" options={VIEWS} value={view} onChange={setView} /></div>
        {linked.length === 0 ? noStrategy : <PlanChart series={series} />}
      </section>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Months</h3>
          {t && (
            <span className="gp-year-pick">
              <button type="button" className="btn ghost icon" aria-label="Previous year" disabled={shownYear <= 1} onClick={() => setYear(shownYear - 1)}>‹</button>
              <select value={shownYear} onChange={(e) => setYear(Number(e.target.value))} aria-label="Plan year">
                {t.years.map((y) => <option key={y.year} value={y.year}>Year {y.year} ({monthLabel(y.months[0].month)} – {monthLabel(y.months[11].month)})</option>)}
              </select>
              <button type="button" className="btn ghost icon" aria-label="Next year" disabled={shownYear >= t.years.length} onClick={() => setYear(shownYear + 1)}>›</button>
            </span>
          )}
          <MonthLegend /></div>
        {linked.length === 0 ? noStrategy : t ? <MonthGrid y={t.years[shownYear - 1]} /> : <p className="muted">Loading…</p>}
      </section>

      <ProjectionTable plan={plan} busy={busy} onMoreYears={() => act(() => planApi.edit(plan.id, { years: Math.min(20, plan.years + 5) }), 'Five more years added.')} />

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete} title={`Delete “${plan.name}”?`}
        description="This deletes the plan and every link to it, history included. It can't be undone.">
        {linked.length > 0 && <p className="gp-small">Strategies using it now: <b>{linked.map((s) => s.name).join(', ')}</b> will stop tracking a plan.</p>}
        <div className="gp-form-actions">
          <button type="button" className="btn ghost" onClick={() => setConfirmDelete(false)}>Cancel</button>
          <button type="button" className="btn gp-danger" disabled={busy} onClick={() => act(async () => { await planApi.delete(plan.id); setConfirmDelete(false); go(HOME); return null; }, 'Deleted.')}>Delete plan</button>
        </div>
      </Dialog>

      <ChangeStrategy open={changing} onClose={() => setChanging(false)} plan={plan} strategies={strategies}
        onDone={(msg) => { setChanging(false); void act(() => planApi.get(plan.id), msg); }} />
    </div>
  );
}

function FactorForm({ factor, rate, onSave }: { factor: number; rate: number; onSave: (f: number) => Promise<void> }) {
  const [v, setV] = useState(String(factor));
  const [err, setErr] = useState('');
  const n = Number(v);
  return (
    <>
      <b>Status rule</b>
      <span className="muted gp-small">On track = actual capital within ± factor × one month's target of plan capital. Saved to your account.</span>
      <label className="field">Factor <input className="num gp-num" value={v} onChange={(e) => setV(e.target.value)} inputMode="decimal" /></label>
      <span className="gp-small">{n > 0 ? `= ±${pct2(n * rate)} of plan capital at ${pct2(rate)} a month` : ''}</span>
      {err && <span className="down gp-small">{err}</span>}
      <span className="gp-form-actions"><PopoverClose className="btn ghost">Cancel</PopoverClose>
        <button type="button" className="btn primary" onClick={async () => {
          try { await onSave(n); setErr(''); } catch (e) { setErr(e instanceof ApiError ? e.message : 'Save failed.'); }
        }}>Save</button></span>
    </>
  );
}

function ChangeStrategy({ open, onClose, plan, strategies, onDone }: {
  open: boolean; onClose: () => void; plan: Plan; strategies: Strategy[]; onDone: (msg: string) => void;
}) {
  const linked = plan.appliedTo ?? [];
  const free = strategies.filter((s) => !linked.some((l) => l.id === s.id));
  const [pick, setPick] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { if (open) { setPick(''); setErr(''); } }, [open]);
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    try { await fn(); onDone(msg); } catch (e) { setErr(e instanceof ApiError ? e.message : 'That failed.'); }
  };
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }} title="Strategies using this plan"
      description="A strategy has one plan at a time: applying this one replaces its current plan (kept in its history).">
      {linked.length ? (
        <ul className="gp-linked">
          {linked.map((s) => <li key={s.id}><span>{s.name}</span>
            <button type="button" className="btn ghost" onClick={() => run(() => planApi.remove(s.id), `Removed from ${s.name}.`)}>Remove</button></li>)}
        </ul>
      ) : <p className="muted gp-small">Not applied to any strategy.</p>}
      <div className="gp-apply">
        <select value={pick} onChange={(e) => setPick(e.target.value)} aria-label="Strategy">
          <option value="">Apply to…</option>
          {free.map((s) => <option key={s.id} value={s.id}>{s.name} · {rupeesWhole(s.capital)}</option>)}
        </select>
        <button type="button" className="btn primary" disabled={!pick}
          onClick={() => run(() => planApi.apply(Number(pick), plan.id), `Applied to ${free.find((s) => s.id === Number(pick))?.name}.`)}>Apply</button>
      </div>
      {err && <p className="down gp-small">{err}</p>}
    </Dialog>
  );
}
