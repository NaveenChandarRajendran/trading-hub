// Trending OI Algo – Tight Exits Overview helpers (pure). Rules: docs/strategies/trending-oi-algo-tight.md.
import type { Tone } from '../../../shared/ui';
import type { TightStopKind, TightView } from '../../trending-oi/logic/api';

const NAMES: Record<TightStopKind, string> = {
  index: 'Index stop', lock: 'Lock stop', premium: 'Premium stop', breakeven: 'Breakeven', trail: 'Premium trail',
};
export const stopName = (k: TightStopKind) => NAMES[k];

/** How much of a loss limit is used: 0 when in profit; tone warn from 60 %, down from 90 %. */
export function lossUsed(pnl: number | null | undefined, limit: number): { pct: number; text: string; tone: Tone } {
  const loss = pnl != null && pnl < 0 ? -pnl : 0;
  const pct = limit > 0 ? Math.min(100, Math.round((loss / limit) * 100)) : 0;
  const tone: Tone = pct >= 90 ? 'down' : pct >= 60 ? 'warn' : 'neutral';
  return { pct, text: `${pct}% of ₹${limit.toLocaleString('en-IN')}`, tone };
}

/** "Premium stop" for the nearest stop, '–' when no open trade or no live price. */
export function nearestText(t: TightView | undefined): string {
  return t?.nearest ? stopName(t.nearest) : '–';
}

/** The time stop line: the deadline while 0.5R hasn't been reached, else that it no longer applies. */
export function timeStopText(t: TightView | undefined): string {
  if (!t || t.r == null) return '–';
  return t.timeStopAt ? `exit at ${t.timeStopAt.slice(0, 5)} unless 0.5R in favour` : 'off (0.5R reached)';
}
