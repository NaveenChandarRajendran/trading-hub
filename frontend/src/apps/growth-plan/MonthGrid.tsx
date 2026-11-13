// The month boxes of one plan year (green = target met, amber = profit below target, red = loss, grey = future, the
// current month outlined), each with its numbers on hover / focus and, on the current month, the catch-up explanation.
// Used by the plan detail page and the Strategies page's Plan tab.
import { pct2, rupeesWhole } from '../../shared/money';
import { monthLabel } from './logic/plan';
import type { TrackMonth, TrackYear } from './logic/tracker';

const sp = (x: number) => pct2(x, true);

/** The catch-up explanation (shared by the month box and the "needed per month" tile). */
export function CatchUpText({ cu }: { cu: NonNullable<TrackYear['catchUp']> }) {
  return (
    <>
      <dl>
        <dt>Back on plan this month alone</dt><dd className="num">{sp(cu.thisMonth)}</dd>
        <dt>Spread over {cu.monthsLeft} month{cu.monthsLeft > 1 ? 's' : ''}</dt><dd className="num">{sp(cu.spread)} / month</dd>
      </dl>
      <p>{cu.shortfall > 0
        ? `You are ${(cu.shortfall * 100).toFixed(2)}% short of plan now. The needed % is more than that simple difference: `
          + 'a loss shrinks the capital, so every later gain is earned on a smaller base, while the plan keeps compounding.'
        : 'You are at or ahead of plan: the plan’s own monthly % is enough.'}</p>
      <p><b>Catching up by taking more risk can make it worse.</b></p>
    </>
  );
}

export function MonthBox({ m, y }: { m: TrackMonth; y: TrackYear }) {
  const cu = m.when === 'current' ? y.catchUp : null;
  return (
    <div className={`pl-box ${m.tone}${m.when === 'current' ? ' current' : ''}`} tabIndex={0}
      aria-label={`${monthLabel(m.month)}: ${m.pct == null ? 'not yet' : sp(m.pct)} of ${sp(m.rate)} target`}>
      <span className="pl-m">{monthLabel(m.month)}</span>
      <span className="pl-a num">{m.pct == null ? '–' : sp(m.pct)}</span>
      <span className="pl-t">target {pct2(m.rate)}</span>
      <div className="pl-tip" role="tooltip">
        <dl>
          <dt>Actual</dt><dd className="num">{m.pct == null ? '–' : `${rupeesWhole(m.net, true)} · ${sp(m.pct)}`}</dd>
          <dt>Target</dt><dd className="num">{rupeesWhole(m.target)} · {pct2(m.rate)}</dd>
          <dt>Start capital</dt><dd className="num">{rupeesWhole(m.start)}</dd>
          <dt>End capital</dt><dd className="num">{m.when === 'future' ? '–' : rupeesWhole(m.end)}</dd>
          <dt>Plan end</dt><dd className="num">{rupeesWhole(m.planEnd)}</dd>
          {m.flows !== 0 && <><dt>Cash flow</dt><dd className="num">{rupeesWhole(m.flows, true)}</dd></>}
        </dl>
        {cu && <CatchUpText cu={cu} />}
      </div>
    </div>
  );
}

export function MonthLegend() {
  return (
    <span className="gp-legend" aria-label="Legend">
      <span><i className="met" /> target met</span><span><i className="below" /> below target</span>
      <span><i className="loss" /> loss</span><span><i className="future" /> future</span><span><i className="current" /> this month</span>
    </span>
  );
}

export function MonthGrid({ y }: { y: TrackYear }) {
  return <div className="pl-months">{y.months.map((m) => <MonthBox key={m.month} m={m} y={y} />)}</div>;
}
