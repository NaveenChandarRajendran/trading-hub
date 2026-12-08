// ORB Quick Overview: types of /api/algos/orb-quick/overview and pure helpers. Rules: docs/strategies/orb-quick.md.
import type { Tone } from '../../../shared/ui';

export type TradeKey = 'breakout' | 'reversal';
export type SlotStatus = 'waiting' | 'armed' | 'in trade' | 'done' | 'skipped' | 'off';

export interface QuickRange { minutes: number; high: number | null; low: number | null; done: boolean }
export interface Slot { key: TradeKey; name: string; status: SlotStatus; reason: string }
export interface QuickTrade {
  trade: TradeKey; name: string; side: 'CE' | 'PE'; strike: number | null; option?: string; lots: number; qty?: number;
  entryAt: string; entrySpot: number | null; entryPrice: number | null; target?: number; stop?: number; best?: number | null;
}
export interface OpenQuickTrade extends QuickTrade { ltp: number | null; pnl: number | null; pointsNow: number | null }
export interface ClosedQuickTrade extends QuickTrade {
  exitAt: string; exitSpot: number | null; exitPrice: number | null; exitReason: string; exitWhy?: string;
  premiumPts: number | null; points: number | null; pnl: number | null; charges: number | null; net: number | null;
}
export interface QuickSettings {
  orMinutes: number; breakoutBufferPts: number; targetPts: number; stopPts: number; maxTrades: number; strikeOffset: number; lots: number;
  dayLossStopPct: number; squareOff: string;
}
export interface QuickOverview {
  asOf: string; spot: number | null; expiry: string | null; dayOpen: number | null; mode: string; stale: boolean;
  halted: boolean; tokenExpired: boolean;
  or: QuickRange | null; slots: Slot[]; open: OpenQuickTrade[]; closed: ClosedQuickTrade[]; trades: number; // or is null with no session
  settings: QuickSettings; funds: { dayPnl: number } | null;
}

export const SLOT_TONE: Record<SlotStatus, Tone> = {
  waiting: 'neutral', armed: 'up', 'in trade': 'accent', done: 'neutral', skipped: 'warn', off: 'neutral',
};

/** OR window text: 15 -> "09:15–09:29". */
export function orWindow(minutes: number): string {
  const end = 9 * 60 + 15 + minutes - 1;
  return `09:15–${String(Math.floor(end / 60)).padStart(2, '0')}:${String(end % 60).padStart(2, '0')}`;
}

/** "1 ITM" / "ATM" / "2 ITM". */
export const strikeText = (offset: number) => (offset ? `${offset} ITM` : 'ATM');

/** Exit reason as shown: target / stop / 15:25 / kill switch. */
export function reasonTone(reason: string): Tone {
  if (reason === 'target') return 'up';
  if (reason === 'stop') return 'down';
  return 'neutral';
}
