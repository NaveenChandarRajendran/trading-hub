// Trending OI Algo – Tight Exits · Overview: the Trending OI panel layout (direction, filters, indicators, levels, open
// position) on its own status route (/api/toi-tight/status), plus "Exits & limits": every stop of the open trade with the
// nearest one, R and lots, the time-stop deadline, and the day / week loss used against the limits. Its own component:
// the classic Trending OI page (../trending-oi/Overview.tsx) is not touched. Rules: docs/strategies/trending-oi-algo-tight.md.
// PAPER TRADING ONLY.
import { inr, signed } from '../../shared/grid';
import { Alert, EmptyState, Pill, Stat } from '../../shared/ui';
import { directionText } from '../trending-oi/logic/view';
import { useLoad } from '../useLoad';
import { tightApi, type TightStatus } from './logic/api';
import { lossUsed, nearestText, stopName, timeStopText } from './logic/view';
import '../oi-breakout/overview.css';
import '../trending-oi/overview.css';
import './overview.css';

const px = (v: number | null | undefined) => (v == null ? '–' : inr(2)(v));
const tone = (v: number | null | undefined) => (!v ? '' : v > 0 ? 'up' : 'down');
const LEVELS = ['S3', 'S2', 'S1', 'R1', 'R2', 'R3'];
const istHm = (epochSec: number) => new Date(epochSec * 1000).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' });

function ExitsCard({ st }: { st: TightStatus }) {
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
  const s = useLoad((sig) => tightApi.status(sig), [], 5000);
  const st = s.data;
  if (!st) return s.error ? <Alert kind="error">{s.error}</Alert> : <EmptyState>Loading the algo…</EmptyState>;
  const { meta, indicators: ind, open: o } = st;
  const dir = directionText(st.direction);
  return (
    <div className="ds algo toi">
      {meta.tokenExpired && <Alert kind="error">Dhan token expired: no live data, no new entries.</Alert>}
      {meta.stale && <Alert kind="warn">Live feed stale: no new entries until NIFTY ticks return.</Alert>}
      <div className="stats">
        <Stat label="Trades today" value={st.tradesToday} delta={`entries ${meta.entryWindow} · square-off ${meta.squareOff}`} />
        <Stat label="Stopped directions" value={st.stopped.length ? st.stopped.join(' · ') : 'none'} delta="after an index or premium stop: no new entry that way" />
        <Stat label="NIFTY" value={px(meta.spot)} delta={meta.expiry ? `options ${meta.expiry} · VWAP future ${meta.future ?? '–'}` : ''} />
        <Stat label="Candles" value={`${meta.candleMin} min`} delta={`own account ₹${inr(0)(meta.capital)}`} />
      </div>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Direction & market</h3>
          <span className="muted">{ind ? `as of the ${istHm(ind.time + meta.candleMin * 60)} candle close` : 'no closed candle yet'}</span></div>
        <div className="toi-market">
          <div><span className="muted">Trending OI</span><span><Pill tone={dir.tone}>{dir.text}</Pill> <span className="toi-dots">{dir.dots}</span>
            {st.direction?.flipAt && <span className="muted"> · last flip {st.direction.flipAt}</span>}</span></div>
          <div><span className="muted">No trade</span><span className={st.noTrade ? 'toi-warn' : 'up'}>{st.noTrade ?? 'clear'}</span></div>
          <div><span className="muted">Supertrend</span><span className="num">{px(ind?.supertrend)} {ind?.stUp == null ? '' : ind.stUp ? <span className="up">▲ up</span> : <span className="down">▼ down</span>}</span></div>
          <div><span className="muted">VWAP (index terms)</span><span className="num">{px(ind?.vwap)}<span className="muted"> · future {px(ind?.vwapFuture)} − basis {px(ind?.basis)}</span></span></div>
          <div><span className="muted">RSI</span><span className="num">{ind?.rsi == null ? '–' : ind.rsi.toFixed(1)}</span></div>
          <div><span className="muted">Levels {st.levelsAt ? `(${st.levelsAt})` : ''}</span>
            <span className="algo-levels">{st.levels ? LEVELS.map((k) => st.levels![k] != null && (
              <span key={k} className={`algo-level ${k.startsWith('R') ? 'down' : 'up'}`}>{k} {inr(0)(st.levels![k])}</span>)) : <span className="muted">locked at 09:30</span>}</span></div>
        </div>
      </section>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Open position</h3></div>
        {!o ? <EmptyState>No open position.</EmptyState> : (
          <div className="toi-open">
            <div className="toi-open-main">
              <Pill tone="accent">{o.side}</Pill>
              <b>NIFTY {o.strike == null ? '–' : inr(0)(o.strike)} {o.side}</b>
              <span>{o.lots} lot{o.lots === 1 ? '' : 's'} · avg {px(o.avg)} · LTP {px(o.ltp)}</span>
              <b className={`num ${tone(o.pnl)}`}>{o.pnl == null ? '–' : signed(2)(o.pnl)}</b>
            </div>
            <div className="toi-open-grid">
              <span>Index stop</span><b>{o.stop.dir} {inr(2)(o.stop.price)}</b>
              <span>Next</span><b>{o.next}</b>
              <span>Adds used</span><b>pyramiding {o.adds.pyr} <span className="muted">(up to {o.caps.pyr} lots; averaging off)</span></b>
              <span>Entry</span><b>{o.entryAt} at index {inr(2)(o.entrySpot)} · R {inr(2)(o.risk)} pts{o.partials ? ` · ${o.partials} partial exit done` : ''}</b>
            </div>
          </div>
        )}
      </section>
      <ExitsCard st={st} />
    </div>
  );
}
