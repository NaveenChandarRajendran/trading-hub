// ORB Quick · Overview: the 15-minute opening range, the two trades (breakout, then the reversal after its stop) with
// their state and the "Why", the open trade with live premium, target, stop and best premium, and today's closed trades.
// Header, log, trades, reports, settings and the kill switch are the hub's shared ones (src/algos/AlgoTabs.tsx).
// Rules: docs/strategies/orb-quick.md.
import { inr, signed } from '../../shared/grid';
import { Alert, EmptyState, Pill, Stat } from '../../shared/ui';
import { hubApi } from '../api';
import { useLoad } from '../useLoad';
import { SLOT_TONE, orWindow, reasonTone, strikeText, type QuickOverview } from './logic/view';
import '../oi-breakout/overview.css';
import '../orb/overview.css';

const px = (v: number | null | undefined) => (v == null ? '–' : inr(2)(v));
const tone = (v: number | null | undefined) => (!v ? '' : v > 0 ? 'up' : 'down');
const pts = (v: number | null | undefined) => (v == null ? '–' : `${v > 0 ? '+' : ''}${v.toFixed(2)}`);
const money = (v: number | null | undefined) => (v == null ? '–' : signed(2)(v));

export default function OrbQuickOverviewPanel() {
  const r = useLoad((sig) => hubApi.overview<QuickOverview>('orb-quick', sig), [], 5000);
  const d = r.data;
  if (!d) return r.error ? <Alert kind="error">{r.error}</Alert> : <EmptyState>Loading the algo…</EmptyState>;
  return <OrbQuickOverviewView d={d} />;
}

/** The panel for one overview response. With no session today (weekend, holiday) `or` is null and there are no slots. */
export function OrbQuickOverviewView({ d }: { d: QuickOverview }) {
  const s = d.settings;
  const o = d.or;
  const open = d.open ?? [];
  const closed = d.closed ?? [];
  const slots = d.slots ?? [];
  const net = closed.reduce((n, t) => n + (t.net ?? 0), 0);
  return (
    <div className="ds algo orb">
      {!o && <Alert kind="info">No ORB Quick session today. The opening range starts at 09:15 on a trading day.</Alert>}
      {d.tokenExpired && <Alert kind="error">Dhan token expired: no live data, no new entries.</Alert>}
      {d.stale && <Alert kind="warn">Live feed stale: no new entries until NIFTY ticks return.</Alert>}
      {d.halted && <Alert kind="warn">Stopped by the kill switch: no new entries.</Alert>}
      <div className="stats">
        <Stat label="Trades today" value={`${d.trades} / ${s.maxTrades}`} delta={`closed net ${money(net)}`} tone={net > 0 ? 'up' : net < 0 ? 'down' : undefined} />
        <Stat label="NIFTY" value={px(d.spot)} delta={d.dayOpen != null ? `open ${px(d.dayOpen)}` : 'opens 09:15'} />
        <Stat label="Exits (premium)" value={`+${s.targetPts} / −${s.stopPts}`} delta={`on every tick · all out at ${s.squareOff}`} />
        <Stat label="Orders" value={`${s.lots} lot${s.lots === 1 ? '' : 's'} · ${strikeText(s.strikeOffset)}`}
          delta={d.expiry ? `expiry ${d.expiry} · day loss stop ${s.dayLossStopPct}%` : `day loss stop ${s.dayLossStopPct}%`} />
      </div>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Opening range</h3><span className="muted">close ≥ high + {s.breakoutBufferPts} → CE · ≤ low − {s.breakoutBufferPts} → PE (spot points)</span></div>
        <div className="orb-ors">
          <div className="orb-or">
            <div className="orb-or-head"><b>{o?.minutes ?? s.orMinutes}m OR</b><span className="muted">{orWindow(o?.minutes ?? s.orMinutes)}</span>
              {o && <Pill tone={o.done ? 'neutral' : 'warn'}>{o.done ? 'locked' : 'forming'}</Pill>}</div>
            {o ? (
              <div className="orb-or-grid">
                <span>High</span><b className="num down">{px(o.high)}</b>
                <span>Low</span><b className="num up">{px(o.low)}</b>
                <span>Size</span><b className="num">{o.high != null && o.low != null ? `${inr(2)(o.high - o.low)} pts` : '–'}</b>
              </div>
            ) : <span className="muted orb-filter">No range today.</span>}
          </div>
        </div>
      </section>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Trades</h3><span className="muted">the reversal only after the breakout's stop</span></div>
        <div className="algos-scroll">
          <table className="t algos-table">
            <thead><tr><th>Trade</th><th>State</th><th>Why</th></tr></thead>
            <tbody>
              {!slots.length && <tr><td colSpan={3} className="muted">No trades today.</td></tr>}
              {slots.map((x) => (
                <tr key={x.key}>
                  <td><b>{x.name}</b></td>
                  <td><Pill tone={SLOT_TONE[x.status] ?? 'neutral'}>{x.status}</Pill></td>
                  <td className="algos-msg">{x.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Open position</h3></div>
        {!open.length ? <EmptyState>No open position.</EmptyState> : (
          <div className="algos-scroll">
            <table className="t algos-table">
              <thead><tr><th>Trade</th><th>Option</th><th className="num">Lots</th><th className="num">Entry</th><th className="num">Premium</th>
                <th className="num">Target</th><th className="num">Stop</th><th className="num">Best</th><th className="num">P&amp;L</th>
                <th className="num">Spot in</th><th className="num">Spot pts</th></tr></thead>
              <tbody>
                {open.map((t) => (
                  <tr key={t.trade}>
                    <td>{t.name}</td><td><Pill tone={t.side === 'CE' ? 'up' : 'down'}>{t.side}</Pill> NIFTY {t.strike == null ? '–' : inr(0)(t.strike)}</td>
                    <td className="num">{t.lots}{t.qty ? ` (${t.qty})` : ''}</td><td className="num">{t.entryAt} @ {px(t.entryPrice)}</td>
                    <td className="num">{px(t.ltp)}</td><td className="num up">{px(t.target)}</td><td className="num down">{px(t.stop)}</td>
                    <td className="num">{px(t.best)}</td><td className={`num ${tone(t.pnl)}`}>{money(t.pnl)}</td>
                    <td className="num">{px(t.entrySpot)}</td><td className={`num ${tone(t.pointsNow)}`}>{pts(t.pointsNow)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head"><h3 className="card-title">Today's closed trades</h3></div>
        {!closed.length ? <EmptyState>No closed trade today.</EmptyState> : (
          <div className="algos-scroll">
            <table className="t algos-table">
              <thead><tr><th>Trade</th><th>Option</th><th className="num">Lots</th><th className="num">Entry</th><th className="num">Exit</th>
                <th className="num">Premium pts</th><th className="num">Spot pts</th><th className="num">Best</th><th>Exit</th>
                <th className="num">Gross</th><th className="num">Charges</th><th className="num">Net</th></tr></thead>
              <tbody>
                {closed.map((t, i) => (
                  <tr key={`${t.trade}-${i}`}>
                    <td>{t.name}</td><td><Pill tone={t.side === 'CE' ? 'up' : 'down'}>{t.side}</Pill> NIFTY {t.strike == null ? '–' : inr(0)(t.strike)}</td>
                    <td className="num">{t.lots}{t.qty ? ` (${t.qty})` : ''}</td>
                    <td className="num">{t.entryAt} @ {px(t.entryPrice)}</td><td className="num">{t.exitAt} @ {px(t.exitPrice)}</td>
                    <td className={`num ${tone(t.premiumPts)}`}>{pts(t.premiumPts)}</td><td className={`num ${tone(t.points)}`}>{pts(t.points)}</td>
                    <td className="num">{px(t.best)}</td>
                    <td title={t.exitWhy}><Pill tone={reasonTone(t.exitReason)}>{t.exitReason}</Pill></td>
                    <td className={`num ${tone(t.pnl)}`}>{money(t.pnl)}</td><td className="num">{px(t.charges)}</td>
                    <td className={`num ${tone(t.net)}`}>{money(t.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
