// Trade Recap chart (TradingView Lightweight Charts): the first account as a baseline series at ₹0 (green above, red
// below), other accounts as thin muted lines, the first account's trades as markers (▲ entry / add, ● partial,
// ▼ exit). Times are IST minutes (logic/recap.ts chartTime). Colours come from the design tokens and follow the
// light / dark switch without a reload.
import { useEffect, useRef, type MutableRefObject } from 'react';
import {
  BaselineSeries, ColorType, LineSeries, createChart, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time, type UTCTimestamp,
  type WhitespaceData, type LineData,
} from 'lightweight-charts';
import { inr } from '../../shared/grid';
import { useTheme } from '../../shared/theme';
import type { RecapAccount } from './logic/api';
import { chartMarkers, lineData } from './logic/recap';

const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const hm = (t: Time) => new Date((t as number) * 1000).toISOString().slice(11, 16); // IST stored as UTC (chartTime)

function themeOptions() {
  const border = token('--border');
  return {
    layout: {
      background: { type: ColorType.Solid, color: token('--surface') },
      textColor: token('--text-2'),
      fontFamily: token('--font') || 'Inter, system-ui, sans-serif',
      attributionLogo: true, // TradingView attribution, required by the Lightweight Charts licence
    },
    grid: { vertLines: { visible: false }, horzLines: { color: border } },
    rightPriceScale: { borderColor: border },
    timeScale: { borderColor: border },
  };
}
const baselineColors = () => ({
  topLineColor: token('--up'), topFillColor1: token('--up-soft'), topFillColor2: token('--surface'),
  bottomLineColor: token('--down'), bottomFillColor1: token('--surface'), bottomFillColor2: token('--down-soft'),
});
const markerColor = (tone: 'up' | 'down' | 'warn') => token(tone === 'up' ? '--up' : tone === 'down' ? '--down' : '--warn');

type Data = (LineData<UTCTimestamp> | WhitespaceData<UTCTimestamp>)[];
const toData = (day: string, a: RecapAccount): Data =>
  lineData(day, a.points).map((p) => (p.value === undefined ? { time: p.time as UTCTimestamp } : { time: p.time as UTCTimestamp, value: p.value }));

export function RecapChart({ day, primary, overlays, chartRef }: {
  day: string; primary: RecapAccount; overlays: RecapAccount[]; chartRef?: MutableRefObject<IChartApi | null>;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const base = useRef<ISeriesApi<'Baseline'> | null>(null);
  const lines = useRef<ISeriesApi<'Line'>[]>([]);
  const marks = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const { mode } = useTheme();

  useEffect(() => {
    const c = createChart(box.current!, {
      autoSize: true,
      ...themeOptions(),
      timeScale: { ...themeOptions().timeScale, timeVisible: true, secondsVisible: false, fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: (t: Time) => hm(t) },
      localization: { locale: 'en-IN', timeFormatter: (t: Time) => `${hm(t)} IST`, priceFormatter: (p: number) => `₹${inr(0)(p)}` },
      crosshair: { mode: 0 },
    });
    base.current = c.addSeries(BaselineSeries, { baseValue: { type: 'price', price: 0 }, lineWidth: 2, ...baselineColors(),
      priceLineVisible: false, lastValueVisible: true });
    marks.current = createSeriesMarkers(base.current, []);
    chart.current = c;
    if (chartRef) chartRef.current = c;
    return () => {
      c.remove();
      chart.current = base.current = marks.current = null;
      lines.current = [];
      if (chartRef) chartRef.current = null;
    };
  }, [chartRef]);

  // data, overlays and markers
  useEffect(() => {
    const c = chart.current;
    if (!c || !base.current) return;
    base.current.setData(toData(day, primary));
    base.current.applyOptions({ title: primary.name });
    lines.current.forEach((s) => c.removeSeries(s));
    lines.current = overlays.map((a) => {
      const s = c.addSeries(LineSeries, { color: token('--text-3'), lineWidth: 1, priceLineVisible: false,
        lastValueVisible: true, crosshairMarkerVisible: false, title: a.name });
      s.setData(toData(day, a));
      return s;
    });
    const m: SeriesMarker<Time>[] = chartMarkers(day, primary.markers).map((x) => ({
      time: x.time as UTCTimestamp, position: x.position, shape: x.shape, color: markerColor(x.tone), text: x.text,
    }));
    marks.current?.setMarkers(m);
    c.timeScale().fitContent();
  }, [day, primary, overlays]);

  // theme: recolour in place. Wait a frame: this effect can run before the ThemeProvider switches data-theme.
  useEffect(() => {
    const id = requestAnimationFrame(() => {
      chart.current?.applyOptions(themeOptions());
      base.current?.applyOptions(baselineColors());
      lines.current.forEach((s) => s.applyOptions({ color: token('--text-3') }));
      marks.current?.setMarkers(chartMarkers(day, primary.markers).map((x) => ({
        time: x.time as UTCTimestamp, position: x.position, shape: x.shape, color: markerColor(x.tone), text: x.text,
      })));
    });
    return () => cancelAnimationFrame(id);
  }, [mode, day, primary]);

  return <div ref={box} className="tr-chart" role="img" aria-label={`P&L through the day: ${primary.name}`} />;
}
