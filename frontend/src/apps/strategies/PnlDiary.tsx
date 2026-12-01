// The P&L diary of one strategy or of all of them (like Dhan's Traders Diary): Weekly / Monthly / Yearly, a snapshot
// (net realised P&L, best day of the period and of all time, trading / traded / in-profit days, streaks), calendars with
// a box per day (coloured by net) and each month's total, the period's summary (gross, net, trades, charges,
// brokerage) and its trades as a list or a grid. Realised only: open positions are in the header's Unbooked.
// Data: /api/strategies/{id|all}/pnl and /pnl/trades (backend strategy_pnl.py); maths: logic/diary.ts.
import { useEffect, useMemo, useState } from 'react';
import { ApiError, API_BASE, requestJson } from '../../shared/api';
import { Alert, EmptyState, Segmented } from '../../shared/ui';
import { rupees, signedRupees, toneOf } from '../paper-trade/format';
import {
  addDays, bestEver, dayLabel, fyLabel, fyMonths, fyOf, isWeekend, monthLabel, monthRange, monthWeeks, monthWindow, periodOf, shade,
  shift, snapshot, totalNet, type DayRow, type View,
} from './logic/diary';
import './pnlDiary.css';

interface DiaryData { rows: DayRow[]; holidays: string[]; today: string }
interface Trade {
  kind: 'trade' | 'fill'; name: string; strategy: string; open?: boolean; entryAt?: string; exitAt?: string | null; qty: number;
  avgBuy?: number | null; avgSell?: number | null; side?: string; price?: number; time?: string; fillKind?: string;
  pnl: number | null; charges: number; net: number | null;
}
const VIEWS = [{ value: 'week', label: 'Weekly' }, { value: 'month', label: 'Monthly' }, { value: 'year', label: 'Yearly' }] as const;
const LAYOUTS = [{ value: 'grid', label: '▦' }, { value: 'list', label: '≡' }] as const;
const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const VIEW_WORD: Record<View, string> = { week: 'Weekly', month: 'Monthly', year: 'Yearly' };
const hm = (t?: string | null) => (t ? t.slice(11, 16) : '–');
const money = (v: number | null | undefined) => <b className={`num ${toneOf(v ?? 0)}`}>{v == null ? '–' : signedRupees(v)}</b>;

export function PnlDiary({ scope }: { scope: number | 'all' }) {
  const [data, setData] = useState<DiaryData | null>(null);
  const [error, setError] = useState('');
  const [view, setView] = useState<View>('month');
  const [anchor, setAnchor] = useState<string | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const [layout, setLayout] = useState<'grid' | 'list'>('list');
  const [trades, setTrades] = useState<{ date: string; trades: Trade[] }[] | null>(null);
  const [tradesErr, setTradesErr] = useState('');

  useEffect(() => {
    const ctrl = new AbortController();
    requestJson<DiaryData>(API_BASE, `/api/strategies/${scope}/pnl`, { signal: ctrl.signal })
      .then((d) => { setData(d); setAnchor((a) => a ?? d.today); setError(''); })
      .catch((e) => { if (e.name !== 'AbortError') setError(e instanceof ApiError ? e.message : 'Could not load the P&L.'); });
    return () => ctrl.abort();
  }, [scope]);

  const today = data?.today ?? '';
  const a = anchor ?? today;
  const period = a ? periodOf(view, a) : null;
  const from = day ?? period?.from ?? '';
  const to = day ?? period?.to ?? '';
  useEffect(() => {
    if (!from || !to) return;
    const ctrl = new AbortController();
    setTrades(null);
    requestJson<{ days: { date: string; trades: Trade[] }[] }>(API_BASE, `/api/strategies/${scope}/pnl/trades?from=${from}&to=${to}`, { signal: ctrl.signal })
      .then((r) => { setTrades(r.days); setTradesErr(''); })
      .catch((e) => { if (e.name !== 'AbortError') setTradesErr(e instanceof ApiError ? e.message : 'Could not load the trades.'); });
    return () => ctrl.abort();
  }, [scope, from, to]);

  const byDate = useMemo(() => new Map((data?.rows ?? []).map((r) => [r.date, r])), [data]);
  const holidays = useMemo(() => new Set(data?.holidays ?? []), [data]);
  if (error) return <Alert kind="error">{error}</Alert>;
  if (!data || !period) return <p className="muted">Loading the P&amp;L…</p>;
  const snap = snapshot(data.rows, period, data.holidays, today);
  const ever = bestEver(data.rows);
  const fy = fyOf(a);
  const go = (next: string) => { setAnchor(next); setDay(null); };
  const weekMax = Math.max(0, ...data.rows.filter((x) => x.date >= period.from && x.date <= period.to).map((x) => Math.abs(x.net)));
  return (
    <div className="pd">
      <div className="pd-bar">
        <Segmented label="Diary view" options={VIEWS} value={view} onChange={(v) => { setView(v); setDay(null); }} />
        <span className="pd-nav">
          <button type="button" className="btn ghost icon" aria-label="Previous" onClick={() => go(shift(view, a, -1))}>‹</button>
          {view === 'year' ? (
            <select value={fy} aria-label="Financial year" onChange={(e) => go(`${e.target.value}-04-01`)}>
              {Array.from({ length: 6 }, (_, i) => fyOf(today) - 4 + i).map((y) => <option key={y} value={y}>{fyLabel(y)}</option>)}
            </select>
          ) : <b className="pd-period">{period.label}</b>}
          <button type="button" className="btn ghost icon" aria-label="Next" onClick={() => go(shift(view, a, 1))}>›</button>
          {a.slice(0, 10) !== today && periodOf(view, today).from !== period.from &&
            <button type="button" className="btn ghost" onClick={() => go(today)}>Today</button>}
        </span>
      </div>

      <section className="card pd-snap" aria-label="Snapshot">
        <h3 className="card-title pd-h">Snapshot for {period.label}</h3>
        <div className="pd-snap-top">
          <div><span className="muted">Net realised P&amp;L</span><span className="pd-big">{money(snap.net)}</span></div>
          <div><span className="muted">Most profitable (in this period)</span>
            <span className="pd-big">{money(snap.best?.net ?? 0)}</span>{snap.best && <span className="muted pd-small">{dayLabel(snap.best.date)}</span>}</div>
          <div><span className="muted">Most profitable (of all time)</span>
            <span className="pd-big">{money(ever?.net ?? 0)}</span>{ever && <span className="muted pd-small">{dayLabel(ever.date)}</span>}</div>
        </div>
        <dl className="pd-snap-row">
          <div><dt>Trading days</dt><dd className="num">{snap.tradingDays}</dd></div>
          <div><dt>Traded on</dt><dd className="num">{snap.tradedOn}</dd></div>
          <div><dt>In-profit days</dt><dd className="num">{snap.inProfit}</dd></div>
          <div><dt>Winning streak</dt><dd className="num">{snap.winningStreak}</dd></div>
          <div><dt>Current streak</dt><dd className={`num ${snap.currentStreak > 0 ? 'up' : snap.currentStreak < 0 ? 'down' : ''}`}>
            {snap.currentStreak > 0 ? `${snap.currentStreak} win${snap.currentStreak > 1 ? 's' : ''}` : snap.currentStreak < 0 ? `${-snap.currentStreak} loss${snap.currentStreak < -1 ? 'es' : ''}` : '0'}</dd></div>
        </dl>
      </section>

      <section className="card pd-cal" aria-label="Calendar">
        {view === 'month' && (
          <>
            <div className="pd-cal-head">
              <h3 className="card-title pd-h">Monthly trades P&amp;L</h3>
              <select value={fy} aria-label="Financial year" onChange={(e) => go(`${e.target.value}-${a.slice(5, 7)}-01`.replace(/^(\d+)-(0[1-3])/, (_m, y, mm) => `${+y + 1}-${mm}`))}>
                {Array.from({ length: 6 }, (_, i) => fyOf(today) - 4 + i).map((y) => <option key={y} value={y}>{fyLabel(y)}</option>)}
              </select>
            </div>
            <div className="pd-months">
              {monthWindow(a.slice(0, 7)).map((ym) => {
                const { from: f, to: t } = monthRange(ym);
                const maxAbs = Math.max(0, ...data.rows.filter((r) => r.date >= f && r.date <= t).map((r) => Math.abs(r.net)));
                const net = totalNet(data.rows, f, t);
                return (
                  <div key={ym} className="pd-month">
                    <button type="button" className={`pd-month-chip ${ym === a.slice(0, 7) ? 'on' : ''}`} onClick={() => go(`${ym}-01`)}>{monthLabel(ym)}</button>
                    <div className="pd-grid" role="grid" aria-label={monthLabel(ym)}>
                      {monthWeeks(ym).flat().map((d, i) => d == null ? <span key={i} /> : (
                        <DayBox key={d} d={d} row={byDate.get(d)} s={shade(d, byDate.get(d), maxAbs, holidays, today)} on={day === d}
                          onPick={() => { setAnchor(d); setDay(day === d ? null : d); }} />
                      ))}
                    </div>
                    <span className={`pd-month-total num ${toneOf(net)}`}>{signedRupees(net)}</span>
                  </div>
                );
              })}
            </div>
            <p className="pd-foot">{monthLabel(a.slice(0, 7))}: number of profitable days is <b>{snap.inProfit}/{snap.tradedOn}</b> traded days</p>
          </>
        )}
        {view === 'week' && (
          <>
            <h3 className="card-title pd-h">Weekly trades P&amp;L</h3>
            <div className="pd-week">
              {Array.from({ length: 7 }, (_, i) => {
                const date = addDays(period.from, i);
                const r = byDate.get(date);
                return (
                  <button key={date} type="button" className={`pd-wday s-${shade(date, r, weekMax, holidays, today)} ${day === date ? 'on' : ''}`}
                    onClick={() => setDay(day === date ? null : date)} disabled={date > today}
                    aria-pressed={day === date}>
                    <span className="muted">{WD[i]}</span><b>{dayLabel(date)}</b>
                    <span className={`num ${toneOf(r?.net ?? 0)}`}>{r ? signedRupees(r.net) : isWeekend(date) ? 'weekend' : holidays.has(date) ? 'holiday' : '–'}</span>
                    {r && <span className="muted pd-small">{r.trades} trade{r.trades === 1 ? '' : 's'}</span>}
                  </button>
                );
              })}
            </div>
          </>
        )}
        {view === 'year' && (
          <>
            <h3 className="card-title pd-h">Yearly trades P&amp;L · {fyLabel(fy)}</h3>
            <div className="pd-year">
              {fyMonths(fy).map((ym) => {
                const { from: f, to: t } = monthRange(ym);
                const s = snapshot(data.rows, { from: f, to: t }, data.holidays, today);
                return (
                  <button key={ym} type="button" className={`pd-ymonth ${s.tradedOn ? (s.net > 0 ? 'up' : s.net < 0 ? 'down' : '') : 'empty'}`}
                    onClick={() => { setView('month'); go(`${ym}-01`); }} disabled={f > today}>
                    <span className="muted">{monthLabel(ym)}</span>
                    <b className={`num ${toneOf(s.net)}`}>{signedRupees(s.net)}</b>
                    <span className="muted pd-small">{s.tradedOn ? `${s.inProfit}/${s.tradedOn} profitable days` : f > today ? '' : 'no trades'}</span>
                  </button>
                );
              })}
            </div>
          </>
        )}
        <span className="pd-legend"><i className="s-down-3" /> loss <i className="s-none" /> no trades <i className="s-up-3" /> profit <i className="s-off" /> weekend / holiday</span>
      </section>

      <section className="card" aria-label="Summary">
        <h3 className="card-title pd-h">{day ? `Day summary for ${dayLabel(day)}` : `${VIEW_WORD[view]} summary for ${period.label}`}</h3>
        <SummaryRow s={day ? snapshot(data.rows, { from: day, to: day }, data.holidays, today) : snap} />
      </section>

      <section className="card" aria-label="Trades">
        <div className="card-head">
          <h3 className="card-title pd-h">{day ? `Trades on ${dayLabel(day)}` : `Daily trades for ${period.label}`}</h3>
          {day && <button type="button" className="btn ghost" onClick={() => setDay(null)}>Show the whole {view === 'week' ? 'week' : view === 'month' ? 'month' : 'year'}</button>}
          <span className="pd-layout"><Segmented label="Trades layout" options={LAYOUTS} value={layout} onChange={setLayout} /></span>
        </div>
        {tradesErr && <Alert kind="error">{tradesErr}</Alert>}
        {trades == null ? <p className="muted">Loading trades…</p> : !trades.length ? (
          <EmptyState><b>No trades found for this period.</b><br /><span className="muted">Closed trades and booked option legs show here.</span></EmptyState>
        ) : layout === 'list' ? <TradeTable days={trades} all={scope === 'all'} /> : <TradeGrid days={trades} all={scope === 'all'} />}
      </section>
    </div>
  );
}

function DayBox({ d, row, s, on, onPick }: { d: string; row?: DayRow; s: string; on: boolean; onPick: () => void }) {
  const tip = `${dayLabel(d)}${row ? `: ${signedRupees(row.net)} net · ${row.trades} trade${row.trades === 1 ? '' : 's'}` : ''}`;
  return (
    <button type="button" className={`pd-day s-${s}${on ? ' on' : ''}`} title={tip} aria-label={tip} onClick={onPick}
      disabled={s === 'future'}>{+d.slice(8, 10)}</button>
  );
}

function SummaryRow({ s }: { s: ReturnType<typeof snapshot> }) {
  return (
    <dl className="pd-sum">
      <div><dt>Overall P&amp;L</dt><dd>{money(s.gross)}</dd></div>
      <div><dt>Net P&amp;L</dt><dd>{money(s.net)}</dd></div>
      <div><dt>Total trades</dt><dd className="num">{s.trades}</dd></div>
      <div><dt title="Brokerage, STT, exchange, SEBI, stamp duty and GST">Charges ⓘ</dt><dd className="num">{rupees(s.charges)}</dd></div>
      <div><dt>Brokerage</dt><dd className="num">{rupees(s.brokerage)}</dd></div>
    </dl>
  );
}

function tradeCells(t: Trade) {
  if (t.kind === 'fill') return { what: `${t.side === 'SELL' ? 'Sell' : 'Buy'} ${t.qty} @ ${rupees(t.price)}${t.fillKind ? ` · ${t.fillKind}` : ''}`, time: hm(t.time) };
  return { what: `${t.qty} · buy ${rupees(t.avgBuy)} → ${t.open ? 'open' : `sell ${rupees(t.avgSell)}`}`, time: `${hm(t.entryAt)} → ${t.open ? '…' : hm(t.exitAt)}` };
}

function TradeTable({ days, all }: { days: { date: string; trades: Trade[] }[]; all: boolean }) {
  return (
    <div className="pd-scroll">
      <table className="t pd-table">
        <thead><tr><th>Date</th>{all && <th className="pd-txt">Strategy</th>}<th className="pd-txt">Instrument</th><th>Time</th><th className="pd-txt">Trade</th><th>P&amp;L</th><th>Charges</th><th>Net</th></tr></thead>
        <tbody>
          {days.flatMap((d) => d.trades.map((t, i) => {
            const c = tradeCells(t);
            return (
              <tr key={`${d.date}-${i}`} className={t.open ? 'pd-open' : ''}>
                <td>{i === 0 ? dayLabel(d.date) : ''}</td>{all && <td className="pd-txt">{t.strategy}</td>}<td className="pd-txt">{t.name}</td>
                <td className="num">{c.time}</td><td className="pd-txt">{c.what}</td>
                <td className={`num ${toneOf(t.pnl ?? 0)}`}>{t.pnl == null ? '–' : signedRupees(t.pnl)}</td>
                <td className="num">{rupees(t.charges)}</td><td className={`num ${toneOf(t.net ?? 0)}`}>{t.net == null ? '–' : signedRupees(t.net)}</td>
              </tr>
            );
          }))}
        </tbody>
      </table>
    </div>
  );
}

function TradeGrid({ days, all }: { days: { date: string; trades: Trade[] }[]; all: boolean }) {
  return (
    <div className="pd-cards">
      {days.map((d) => {
        const net = d.trades.reduce((s, t) => s + (t.net ?? 0), 0);
        return (
          <div key={d.date} className="pd-daycard">
            <div className="pd-daycard-head"><b>{dayLabel(d.date)}</b><span className={`num ${toneOf(net)}`}>{signedRupees(Math.round(net * 100) / 100)}</span></div>
            {d.trades.map((t, i) => (
              <div key={i} className="pd-daycard-row"><span>{t.name}{all ? <span className="muted"> · {t.strategy}</span> : null}{t.open ? <span className="muted"> · open</span> : null}</span>
                <span className={`num ${toneOf(t.net ?? 0)}`}>{t.net == null ? '–' : signedRupees(t.net)}</span></div>
            ))}
          </div>
        );
      })}
    </div>
  );
}
