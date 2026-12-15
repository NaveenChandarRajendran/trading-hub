// Trade Recap: a paper account's P&L through the day (09:15-15:30 IST, sampled each minute by backend/pnl_recorder.py),
// with peak, low, how much was given back and the trades on the curve; other accounts overlaid. Live today, any past
// day from the recorder's first day. Read-only, PAPER ONLY. ADR 0020.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import type { IChartApi } from 'lightweight-charts';
import { downloadCsv, toCsv } from '../../shared/csv';
import { inr, signed } from '../../shared/grid';
import { Alert, EmptyState, Pill, Popover, Stat, Status } from '../../shared/ui';
import { RecapChart } from './RecapChart';
import { recapApi, type RecapAccount, type RecapAccountRef, type RecapDay, type RecapSource } from './logic/api';
import {
  TRADE_HEADER, emptyReason, gaps, istDay, longDay, nextPollMs, pageStatus, parseParams, tradeRows,
} from './logic/recap';
import './trade-recap.css';

const STORE_KEY = 'trade-recap.accounts';
const MAX_ACCOUNTS = 6;
const money = (v: number | null | undefined) => (v == null ? '–' : `${v < 0 ? '−' : ''}₹${inr(2)(Math.abs(v))}`);
const tone = (v: number | null | undefined) => (v == null || v === 0 ? undefined : v > 0 ? 'up' as const : 'down' as const);

/** Where the data comes from (the backend; MOCK mode plugs saved scenarios in here). */
function pickSource(_mock: string | null): { source: RecapSource; mock: string | null } {
  return { source: recapApi, mock: null };
}

function defaultSelection(list: RecapAccountRef[], wanted: number[], strategy: string | null): number[] {
  const ids = new Set(list.map((a) => a.id));
  if (wanted.length) return wanted.filter((i) => ids.has(i)).slice(0, MAX_ACCOUNTS);
  if (strategy) {
    const hit = list.find((a) => a.active && a.name === strategy) ?? list.find((a) => a.name.startsWith(strategy));
    if (hit) return [hit.id];
  }
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) ?? '[]') as number[];
    const ok = saved.filter((i) => ids.has(i));
    if (ok.length) return ok.slice(0, MAX_ACCOUNTS);
  } catch { /* ignore a bad saved value */ }
  const classic = list.find((a) => a.active && a.name === 'Trending OI Algo');
  const tight = list.find((a) => a.active && a.name.startsWith('Trending OI Algo – Tight'));
  const pair = [classic, tight].filter(Boolean).map((a) => a!.id);
  return pair.length ? pair : list.filter((a) => a.active).slice(0, 1).map((a) => a.id);
}

export default function TradeRecapApp() {
  const { search } = useLocation();
  const params = useMemo(() => parseParams(search), [search]);
  const { source, mock } = useMemo(() => pickSource(params.mock), [params.mock]);
  const [accounts, setAccounts] = useState<RecapAccountRef[] | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [day, setDay] = useState(params.day ?? istDay(new Date()));
  const [data, setData] = useState<RecapDay | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const chartRef = useRef<IChartApi | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    source.accounts(ac.signal).then((list) => {
      setAccounts(list);
      setSelected(defaultSelection(list, params.accounts, params.strategy));
    }).catch((e) => !ac.signal.aborted && setError(String((e as Error).message ?? e)));
    return () => ac.abort();
  }, [source, params.accounts, params.strategy]);

  const load = useCallback((signal?: AbortSignal) => {
    if (!selected.length) return Promise.resolve();
    setLoading(true);
    return source.day(day, selected, signal)
      .then((d) => { setData(d); setError(null); })
      .catch((e) => { if (!signal?.aborted) setError(String((e as Error).message ?? e)); })
      .finally(() => setLoading(false));
  }, [source, day, selected]);

  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    return () => ac.abort();
  }, [load]);

  // live: refresh once a minute at hh:mm:05 (after the recorder's hh:mm:03 write)
  useEffect(() => {
    if (!data?.live || data.day !== day) return;
    let t = 0;
    const next = () => { t = window.setTimeout(() => { load().finally(next); }, nextPollMs(new Date())); };
    next();
    return () => window.clearTimeout(t);
  }, [data?.live, data?.day, day, load]);

  const toggle = (id: number) => {
    const next = selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id].slice(0, MAX_ACCOUNTS);
    setSelected(next);
    try { localStorage.setItem(STORE_KEY, JSON.stringify(next)); } catch { /* private mode */ }
  };

  const shown = data && data.day === day ? data : null;
  const ordered: RecapAccount[] = shown ? selected.map((i) => shown.accounts.find((a) => a.id === i)).filter(Boolean) as RecapAccount[] : [];
  const primary = ordered[0];
  const overlays = ordered.slice(1).filter((a) => a.points.length);
  const status = shown ? pageStatus(shown, new Date()) : null;
  const names = (accounts ?? []).filter((a) => selected.includes(a.id)).map((a) => a.name);

  const png = () => {
    const c = chartRef.current;
    if (!c || !primary) return;
    const shot = c.takeScreenshot();
    const css = getComputedStyle(document.documentElement);
    const head = 44;
    const out = document.createElement('canvas');
    out.width = shot.width;
    out.height = shot.height + head;
    const g = out.getContext('2d')!;
    g.fillStyle = css.getPropertyValue('--surface').trim();
    g.fillRect(0, 0, out.width, out.height);
    g.fillStyle = css.getPropertyValue('--text').trim();
    g.font = '600 15px Inter, system-ui, sans-serif';
    g.fillText(`${ordered.map((a) => a.name).join(' vs ')} · ${longDay(day)}`, 12, 19);
    g.fillStyle = css.getPropertyValue('--text-2').trim();
    g.font = '12px Inter, system-ui, sans-serif';
    g.fillText(`Final ${money(primary.final)} · Peak ${money(primary.peak?.net)} ${primary.peak?.t ?? ''} · Low ${money(primary.low?.net)} ${primary.low?.t ?? ''} · Gave back ${money(primary.gaveBack)}${mock ? ' · MOCK DATA' : ''}`, 12, 36);
    g.drawImage(shot, 0, head);
    out.toBlob((b) => {
      if (!b) return;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(b);
      a.download = `trade-recap-${day}-${primary.name.replace(/[^\w]+/g, '-')}.png`;
      a.click();
      URL.revokeObjectURL(a.href);
    });
  };

  const csv = () => primary && downloadCsv(`trade-recap-${day}-${primary.name.replace(/[^\w]+/g, '-')}.csv`, toCsv(TRADE_HEADER, tradeRows(primary.trades)));

  return (
    <div className="ds tr">
      <div className="card toolbar">
        <label className="field"><span>Day</span>
          <input type="date" value={day} max={shown?.today ?? istDay(new Date())} onChange={(e) => e.target.value && setDay(e.target.value)} />
        </label>
        <div className="field"><span>Accounts</span>
          <Popover label="Accounts" align="start" trigger={
            <button type="button" className="btn tr-accounts" aria-haspopup="dialog">
              {names.length ? names.join(', ') : 'Choose accounts'} ▾
            </button>}>
            <div className="tr-account-list">
              {(accounts ?? []).map((a) => (
                <label key={a.id} className={`tr-account ${a.active ? '' : 'muted'}`}>
                  <input type="checkbox" checked={selected.includes(a.id)} onChange={() => toggle(a.id)}
                    disabled={!selected.includes(a.id) && selected.length >= MAX_ACCOUNTS} />
                  <span>{a.name}</span><span className="muted">{a.kind}</span>
                </label>
              ))}
              {accounts && !accounts.length && <span className="muted">No paper accounts yet.</span>}
              <span className="muted tr-hint">The first ticked account is the main curve; the others are overlaid (up to {MAX_ACCOUNTS}).</span>
            </div>
          </Popover>
        </div>
        <div className="toolbar-end">
          {mock && <Pill tone="warn">MOCK DATA · {mock}</Pill>}
          {status && (status.kind === 'closed' ? <Pill tone="neutral">Market closed</Pill>
            : status.kind === 'past' ? <Pill tone="neutral">{status.text}</Pill>
            : <Status kind={status.kind}>{status.text}</Status>)}
          {loading && <span className="muted">Loading…</span>}
          <button type="button" className="btn ghost" onClick={png} disabled={!primary?.points.length}>PNG</button>
        </div>
      </div>

      {error && <Alert kind="error">{error}{shown ? ' Showing the last data received.' : ''}</Alert>}

      {primary && primary.points.length > 0 && (
        <div className="stats">
          <Stat label={`Final · ${primary.name}`} value={<span className={`num ${tone(primary.final) ?? ''}`}>{signedMoney(primary.final)}</span>} />
          <Stat label="Peak" value={<span className="num">{signedMoney(primary.peak?.net)}</span>} delta={primary.peak ? `at ${primary.peak.t} IST` : undefined} />
          <Stat label="Low" value={<span className="num">{signedMoney(primary.low?.net)}</span>} delta={primary.low ? `at ${primary.low.t} IST` : undefined} />
          <Stat label="Gave back" value={<span className={`num ${primary.gaveBack ? 'down' : ''}`}>{money(primary.gaveBack)}</span>} delta="peak − final" />
          <Stat label="Won / Lost" value={<span className="num">{primary.won} / {primary.lost}</span>} delta={`${primary.trades.length} trade${primary.trades.length === 1 ? '' : 's'}`} />
        </div>
      )}

      <section className="card">
        <div className="card-head">
          <h3 className="card-title">P&L through the day</h3>
          {ordered.length > 1 && (
            <span className="tr-legend">
              {ordered.map((a, i) => (
                <span key={a.id} className={i === 0 ? 'tr-key main' : 'tr-key'}>{a.name} <b className={`num ${tone(a.final) ?? ''}`}>{signedMoney(a.final)}</b></span>
              ))}
            </span>
          )}
        </div>
        {!accounts && !error && <EmptyState>Loading the accounts…</EmptyState>}
        {accounts && !selected.length && <EmptyState>Choose an account in the toolbar.</EmptyState>}
        {shown && selected.length > 0 && (primary?.points.length
          ? <RecapChart day={day} primary={primary} overlays={overlays} chartRef={chartRef} />
          : <EmptyState>{emptyReason(shown, primary, new Date())}</EmptyState>)}
        <p className="card-foot">
          net = realized + unrealized − charges, sampled each minute (IST); ▲ entry / add · ● partial · ▼ exit.
          {primary && gaps(primary.points) > 0 && ` ${gaps(primary.points)} minute(s) not recorded (gaps, not filled in).`}
        </p>
      </section>

      {primary && (
        <section className="card">
          <div className="card-head">
            <h3 className="card-title">Trades · {primary.name}</h3>
            <button type="button" className="btn ghost" onClick={csv} disabled={!primary.trades.length}>CSV</button>
          </div>
          {primary.trades.length ? (
            <table className="t tr-trades">
              <thead><tr>{TRADE_HEADER.map((h) => <th key={h}>{h}</th>)}</tr></thead>
              <tbody>
                {primary.trades.map((t, i) => (
                  <tr key={i}>
                    <td>{t.entry}</td><td>{t.exit ?? <Pill tone="accent">open</Pill>}</td><td>{t.name}</td>
                    <td className="num">{t.qty}</td><td className="num">{t.avgIn == null ? '–' : inr(2)(t.avgIn)}</td>
                    <td className="num">{t.avgOut == null ? '–' : inr(2)(t.avgOut)}</td>
                    <td className={`num ${tone(t.gross) ?? ''}`}>{signed(2)(t.gross)}</td>
                    <td className="num">{inr(2)(t.charges)}</td>
                    <td className={`num ${tone(t.net) ?? ''}`}>{signed(2)(t.net)}</td>
                    <td>{t.reason || <span className="muted">–</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <EmptyState>No trades on this day.</EmptyState>}
        </section>
      )}
    </div>
  );
}

function signedMoney(v: number | null | undefined) {
  if (v == null) return '–';
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}₹${inr(2)(Math.abs(v))}`;
}
