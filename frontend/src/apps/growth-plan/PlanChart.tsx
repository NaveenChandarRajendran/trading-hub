// Plan capital vs actual capital (Lightweight Charts): the plan solid up to now, dashed with a shaded area for the
// future months; the actual capital of the selected strategy up to now. Hover: the month, both values and the gap.
// Data: logic/view.ts chartSeries (projection + tracker), nothing recalculated here.
import { AreaSeries, ColorType, LineSeries, LineStyle, createChart, type IChartApi, type ISeriesApi, type Time } from 'lightweight-charts';
import { useEffect, useRef, useState } from 'react';
import { rupeesWhole } from '../../shared/money';
import { useTheme } from '../../shared/theme';
import { withAlpha } from '../dashboard/logic/levelLines';
import { monthLabel } from './logic/plan';
import type { Series } from './logic/view';

const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const theme = () => {
  const border = token('--border');
  return {
    layout: { background: { type: ColorType.Solid, color: token('--surface') }, textColor: token('--text-2'),
      fontFamily: token('--font') || 'Inter, system-ui, sans-serif', attributionLogo: true },
    grid: { vertLines: { color: withAlpha(border, 0.5) }, horzLines: { color: withAlpha(border, 0.5) } },
    rightPriceScale: { borderColor: border }, timeScale: { borderColor: border },
  };
};
const compactAxis = (v: number) => (Math.abs(v) >= 1e7 ? `${(v / 1e7).toFixed(2)} Cr` : Math.abs(v) >= 1e5 ? `${(v / 1e5).toFixed(2)} L` : Math.round(v).toLocaleString('en-IN'));
const ym = (t: Time) => (typeof t === 'string' ? t.slice(0, 7) : '');

interface Hover { x: number; month: string; plan: number | null; actual: number | null }

export function PlanChart({ series, height = 300 }: { series: Series; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const s = useRef<{ past: ISeriesApi<'Line'>; future: ISeriesApi<'Area'>; actual: ISeriesApi<'Line'> } | null>(null);
  const points = useRef(0);
  const show = useRef<() => void>(() => undefined);
  const [hover, setHover] = useState<Hover | null>(null);
  const { mode } = useTheme();

  useEffect(() => {
    const c = createChart(box.current!, { ...theme(), height, autoSize: true, handleScroll: false, handleScale: false,
      localization: { priceFormatter: compactAxis }, crosshair: { horzLine: { visible: false } },
      timeScale: { borderColor: token('--border'), fixLeftEdge: true, fixRightEdge: true } });
    const past = c.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: false, title: '' });
    const future = c.addSeries(AreaSeries, { lineWidth: 2, lineStyle: LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false });
    const actual = c.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: true });
    chart.current = c;
    // every month in view: set the range explicitly (fitContent alone kept the range of the first series set), again
    // whenever the box changes size (autoSize measures it a moment later)
    const showAll = () => { if (points.current > 1) c.timeScale().setVisibleLogicalRange({ from: 0, to: points.current - 1 }); };
    c.timeScale().subscribeSizeChange(showAll);
    show.current = showAll;
    s.current = { past, future, actual };
    c.subscribeCrosshairMove((p) => {
      if (!p.time || !p.point || !s.current) { setHover(null); return; }
      const v = (x: ISeriesApi<'Line'> | ISeriesApi<'Area'>) => {
        const d = p.seriesData.get(x) as { value?: number } | undefined;
        return d?.value ?? null;
      };
      setHover({ x: p.point.x, month: ym(p.time), plan: v(s.current.past) ?? v(s.current.future), actual: v(s.current.actual) });
    });
    return () => { c.remove(); chart.current = null; s.current = null; };
  }, [height]);

  // colours follow the theme (a frame later: the provider switches data-theme after this effect)
  useEffect(() => {
    const id = requestAnimationFrame(() => {
      if (!chart.current || !s.current) return;
      chart.current.applyOptions(theme());
      const plan = token('--text-2');
      s.current.past.applyOptions({ color: plan });
      s.current.future.applyOptions({ lineColor: plan, topColor: withAlpha(token('--text-3'), 0.18), bottomColor: withAlpha(token('--text-3'), 0.02) });
      s.current.actual.applyOptions({ color: token('--accent') });
    });
    return () => cancelAnimationFrame(id);
  }, [mode]);

  const dataKey = JSON.stringify(series); // re-apply only when the numbers change (not on every hover re-render)
  useEffect(() => {
    if (!s.current) return;
    const cut = series.nowIndex;
    points.current = series.plan.length;
    // the future part starts at the last past point, so the two plan pieces meet
    s.current.past.setData(series.plan.slice(0, Math.max(cut, 0)) as never);
    s.current.future.setData(series.plan.slice(Math.max(cut - 1, 0)) as never);
    s.current.actual.setData(series.actual as never);
    show.current();
    const id = requestAnimationFrame(() => show.current());
    return () => cancelAnimationFrame(id);
  }, [dataKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const gap = hover && hover.plan != null && hover.actual != null ? hover.actual - hover.plan : null;
  return (
    <div className="gp-chart" ref={box} style={{ height }}>
      {hover && (
        <div className="gp-chart-tip" style={{ left: Math.min(hover.x + 12, (box.current?.clientWidth ?? 400) - 210) }} role="status">
          <b>{hover.month ? monthLabel(hover.month) : ''}</b>
          <span>Plan <b className="num">{rupeesWhole(hover.plan)}</b></span>
          <span>Actual <b className="num">{hover.actual == null ? '–' : rupeesWhole(hover.actual)}</b></span>
          {gap != null && <span>Gap <b className={`num ${gap > 0 ? 'up' : gap < 0 ? 'down' : ''}`}>{rupeesWhole(gap, true)}</b></span>}
        </div>
      )}
    </div>
  );
}
