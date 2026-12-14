// Types + the status call of the Trending OI Algo – Tight Exits (backend/toi_tight_api.py, /api/toi-tight). PAPER ONLY.
// The status is the Trending OI shape (trending-oi/logic/api.ts, unchanged) plus "tight". Rules:
// docs/strategies/trending-oi-algo-tight.md.
import { API_BASE, getJson } from '../../../shared/api';
import type { ToiStatus } from '../../trending-oi/logic/api';

/** Every stop of the open trade (away = option rupees to it), the nearest one, R, lots, the time-stop deadline (null
 *  once 0.5R was reached or the time stop is off), the day / week loss vs the limits and the halts. */
export type TightStopKind = 'index' | 'lock' | 'premium' | 'breakeven' | 'trail';
export interface TightStop { kind: TightStopKind; label: string; away: number | null }
export interface TightView {
  day: { pnl: number; limit: number; halt: string | null };
  week: { net: number | null; limit: number; halt: string | null };
  riskPerTrade: number; protectAt: number;
  stops: TightStop[]; nearest: TightStopKind | null;
  r?: number; lots?: number; lockStep?: number; mfe?: number; timeStopAt?: string | null; partialDone?: boolean;
}
export type TightStatus = ToiStatus & { tight?: TightView };

export const tightApi = {
  status: (signal?: AbortSignal) => getJson<TightStatus>(API_BASE, '/api/toi-tight/status', signal),
};
