// Trending OI Algo – Tight Exits · Overview: the Trending OI Overview (same entries: direction, filters, indicators,
// levels, open position) on its own status route, plus "Exits & limits": every stop of the open trade with the nearest
// one, R and lots, the time-stop deadline, and the day / week loss used against the limits. Rules:
// docs/strategies/trending-oi-algo-tight.md. PAPER TRADING ONLY.
import { inr, signed } from '../../shared/grid';
import { Alert, EmptyState, Pill } from '../../shared/ui';
import { toiStatusAt, type ToiStatus } from '../trending-oi/logic/api';
import { ToiOverview } from '../trending-oi/Overview';
import { lossUsed, nearestText, stopName, timeStopText } from './logic/view';
import './overview.css';

const load = toiStatusAt('/api/toi-tight');

function ExitsCard({ st }: { st: ToiStatus }) {
  const t = st.tight;
  if (!t) return null;
  const day = lossUsed(t.day.pnl, t.day.limit);
  const week = lossUsed(t.week.net, t.week.limit);
  return (
    <section className="card tight">
      <div className="card-head"><h3 className="card-title">Exits & limits</h3>
        <span className="muted">risk per trade ₹{inr(0)(t.riskPerTrade)} · half once the day is +₹{inr(0)(t.protectAt)}</span></div>
      {t.day.halt && <Alert kind="error">{t.day.halt}</Alert>}
      {t.week.halt && <Alert kind="warn">{t.week.halt}</Alert>}
      <div className="toi-open-grid">
        <span>Nearest stop</span>
        <b>{t.stops.length ? <Pill tone={t.nearest ? 'warn' : 'neutral'}>{nearestText(t)}</Pill> : <span className="muted">no open trade</span>}</b>
        {t.stops.map((x) => (
          <span key={x.kind} className="tight-stop-row">
            <span>{stopName(x.kind)}</span>
            <b className={x.kind === t.nearest ? 'tight-nearest' : ''}>{x.label}{x.away == null ? '' : ` · ₹${inr(2)(x.away)} away`}</b>
          </span>
        ))}
        <span>R · lots</span><b>{t.r == null ? '–' : `${inr(2)(t.r)} pts · ${t.lots} lot${t.lots === 1 ? '' : 's'} · ladder step ${t.lockStep ?? 0}/3`}</b>
        <span>Time stop</span><b>{timeStopText(t)}</b>
        <span>Day loss</span><b className={day.tone === 'neutral' ? '' : day.tone}>{signed(2)(t.day.pnl)} · {day.text} (exit all)</b>
        <span>Week loss</span><b className={week.tone === 'neutral' ? '' : week.tone}>{t.week.net == null ? '–' : signed(2)(t.week.net)} · {week.text} (no entries)</b>
      </div>
      {!t.stops.length && <EmptyState>Stops show here while a trade is open.</EmptyState>}
    </section>
  );
}

export default function TightOverview() {
  return <ToiOverview load={load} extra={(st) => <ExitsCard st={st} />} />;
}
