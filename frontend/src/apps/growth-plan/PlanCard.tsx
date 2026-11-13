// One plan on the home: summary, linked strategy chip (+N with every linked strategy's status on hover), status pill,
// this month's progress, and a plan-vs-actual sparkline. The whole card opens the plan (Enter / click).
import { useNavigate } from 'react-router-dom';
import { pct2, rupeesCompact } from '../../shared/money';
import { Menu, Pill, Tip } from '../../shared/ui';
import type { Plan } from './logic/api';
import { monthLabel } from './logic/plan';
import type { Standing } from './logic/tracker';
import { STANDING_LABEL, chartSeries, methodSummary, planPath, summaryOf, trackOf } from './logic/view';
import { Sparkline } from './Sparkline';
import type { TrackerState } from './usePlans';

export const STANDING_TONE: Record<Standing, 'up' | 'neutral' | 'warn'> = { ahead: 'up', 'on track': 'neutral', behind: 'warn' };

export function StandingPill({ s }: { s: Standing | null | undefined }) {
  if (!s) return <Pill tone="neutral">Not started</Pill>;
  return <span className={`gp-standing ${s.replace(' ', '-')}`}><Pill tone={STANDING_TONE[s]}>{STANDING_LABEL[s]}</Pill></span>;
}

export function PlanCard({ plan, trackers, factor, onUnarchive }: {
  plan: Plan;
  trackers: Record<number, TrackerState>;
  factor: number;
  onUnarchive?: (p: Plan) => void;
}) {
  const go = useNavigate();
  const archived = !!plan.archivedAt;
  const linked = plan.appliedTo ?? [];
  const first = linked[0];
  const data = first ? trackers[first.id] : undefined;
  const t = data && data !== 'error' ? trackOf(data, factor) : null;
  const sum = t ? summaryOf(t) : null;
  const series = chartSeries(plan, t, 'months');
  const yearEnd = t ? Math.min(series.plan.length, (sum!.year) * 12) : 12;
  const open = () => { if (!archived) go(planPath(plan.id)); };
  const statusOf = (id: number) => {
    const d = trackers[id];
    if (d === undefined) return <span className="muted">…</span>;
    if (d === 'error') return <span className="muted">unavailable</span>;
    const tt = trackOf(d, factor);
    return <StandingPill s={tt ? summaryOf(tt).standing : null} />;
  };

  return (
    <div className={`card gp-card${archived ? ' archived' : ''}`} role={archived ? undefined : 'link'} tabIndex={archived ? -1 : 0}
      aria-label={archived ? `${plan.name} (archived)` : `Open ${plan.name}`} onClick={open}
      onKeyDown={(e) => { if (e.key === 'Enter') open(); }}>
      <div className="gp-card-head">
        <b className="gp-card-name">{plan.name}</b>
        {archived ? <Pill tone="neutral">Archived</Pill> : first ? <StandingPill s={sum?.standing} /> : null}
        {archived && onUnarchive && (
          <span className="gp-card-menu" onClick={(e) => e.stopPropagation()}>
            <Menu label={`${plan.name} actions`} trigger={<button type="button" className="btn ghost icon" aria-label={`${plan.name} actions`}>⋯</button>}
              items={[{ label: 'Unarchive', onSelect: () => onUnarchive(plan) }]} />
          </span>
        )}
      </div>
      <span className="muted gp-card-line">{methodSummary(plan)}</span>
      <span className="gp-card-line">Start <b className="num">{rupeesCompact(plan.initialCapital)}</b> · from {monthLabel(plan.startMonth)}</span>
      <span className="gp-card-chips" onClick={(e) => e.stopPropagation()}>
        {!first ? <span className="gp-chip muted">Not applied</span> : (
          <>
            <span className="gp-chip">{first.name}</span>
            {linked.length > 1 && (
              <Tip text={<ul className="gp-tip-list">{linked.map((s) => <li key={s.id}><span>{s.name}</span>{statusOf(s.id)}</li>)}</ul>}>
                <span className="gp-chip gp-chip-more" tabIndex={0} aria-label={`${linked.length - 1} more linked strategies`}>{`+${linked.length - 1}`}</span>
              </Tip>
            )}
          </>
        )}
      </span>
      {sum?.thisMonth ? (
        <span className="gp-month">
          <span>This month <b className={`num ${sum.thisMonth.actualPct >= sum.thisMonth.targetPct ? 'up' : sum.thisMonth.actualPct < 0 ? 'down' : ''}`}>
            {pct2(sum.thisMonth.actualPct, true)}</b> of {pct2(sum.thisMonth.targetPct)}</span>
          <span className="gp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(sum.thisMonth.progress * 100)}>
            <i style={{ width: `${sum.thisMonth.progress * 100}%` }} className={sum.thisMonth.progress >= 1 ? 'met' : ''} /></span>
        </span>
      ) : <span className="muted gp-card-line">{first ? (data === undefined ? 'Loading…' : data === 'error' ? 'Progress unavailable' : 'Starts later') : 'Apply it to a strategy to track progress.'}</span>}
      <Sparkline plan={series.plan.slice(0, yearEnd).map((p) => p.value)} actual={series.actual.map((p) => p.value)}
        label={`${plan.name}: plan vs actual capital`} />
    </div>
  );
}
