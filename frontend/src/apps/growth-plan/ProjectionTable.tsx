// The plan's projection (logic/plan.ts), collapsed by default: one row per plan year (start, target %, end, profit);
// a year opens to its months. "+5 years" up to 20; CSV of every month.
import { Fragment, useMemo, useState } from 'react';
import { downloadCsv, toCsv } from '../../shared/csv';
import { pct2, rupeesWhole } from '../../shared/money';
import { Tip } from '../../shared/ui';
import type { Plan } from './logic/api';
import { MAX_YEARS, monthLabel, projection } from './logic/plan';
import { canAddYears } from './logic/view';

export function ProjectionTable({ plan, onMoreYears, busy }: { plan: Plan; onMoreYears: () => void; busy: boolean }) {
  const [open, setOpen] = useState(false);
  const [openYear, setOpenYear] = useState<number | null>(null);
  const proj = useMemo(() => projection(plan.initialCapital, plan.yearlyPct, plan.method, plan.startMonth, plan.years),
    [plan.initialCapital, plan.yearlyPct, plan.method, plan.startMonth, plan.years]);
  const csv = () => downloadCsv(`${plan.name.replace(/\W+/g, '-')}-projection.csv`, toCsv(
    ['year', 'month', 'start_capital', 'target_pct', 'target_profit', 'end_capital'],
    proj.months.map((m) => [m.year, m.month, Math.round(m.start), +(m.rate * 100).toFixed(4), Math.round(m.target), Math.round(m.end)])));
  const more = !canAddYears(plan.years);

  return (
    <section className="card gp-proj">
      <div className="card-head">
        <button type="button" className="gp-disclose" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <span aria-hidden>{open ? '▾' : '▸'}</span> Projection · {plan.years} years
          <span className="muted"> · ends {rupeesWhole(proj.years[proj.years.length - 1].end)}</span>
        </button>
        <span className="gp-proj-actions">
          <Tip text={more ? `Up to ${MAX_YEARS} years` : `Show ${Math.min(MAX_YEARS, plan.years + 5)} years`} disabled={more || busy}>
            <button type="button" className="btn ghost" disabled={more || busy || !!plan.archivedAt} onClick={onMoreYears}>+5 years</button>
          </Tip>
          <button type="button" className="btn ghost" onClick={csv}>CSV</button>
        </span>
      </div>
      {open && (
        <div className="gp-scroll">
          <table className="t gp-table">
            <thead><tr><th className="gp-left">Year</th><th className="gp-left">Months</th><th>Start</th><th>Target %</th><th>End</th><th>Profit</th></tr></thead>
            <tbody>
              {proj.years.map((y) => (
                <Fragment key={y.year}>
                  <tr className="gp-year-row" tabIndex={0} aria-expanded={openYear === y.year}
                    onClick={() => setOpenYear(openYear === y.year ? null : y.year)}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setOpenYear(openYear === y.year ? null : y.year); } }}>
                    <td className="gp-left"><span aria-hidden>{openYear === y.year ? '▾' : '▸'}</span> Year {y.year}</td>
                    <td className="gp-left">{monthLabel(y.from)} – {monthLabel(y.to)}</td>
                    <td className="num">{rupeesWhole(y.start)}</td><td className="num">{pct2(y.rate)}</td>
                    <td className="num">{rupeesWhole(y.end)}</td><td className="num up">{rupeesWhole(y.profit, true)}</td>
                  </tr>
                  {openYear === y.year && proj.months.filter((m) => m.year === y.year).map((m) => (
                    <tr key={m.month} className="gp-month-row">
                      <td className="gp-left" /><td className="gp-left">{monthLabel(m.month)}</td>
                      <td className="num">{rupeesWhole(m.start)}</td><td className="num">{pct2(m.rate)}</td>
                      <td className="num">{rupeesWhole(m.end)}</td><td className="num">{rupeesWhole(m.target, true)}</td>
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
