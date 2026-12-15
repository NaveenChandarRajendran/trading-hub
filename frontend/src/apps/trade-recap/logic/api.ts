// Types + calls for Trade Recap (backend/recap_api.py, ADR 0020). PAPER ONLY, read-only. Times are IST "HH:MM";
// money is ₹ after charges; quantities in units.
import { API_BASE, getJson } from '../../../shared/api';

export interface RecapPoint { t: string; net: number }
export interface RecapMarker { t: string; kind: 'entry' | 'add' | 'partial' | 'exit'; label: string }
export interface RecapTrade {
  entry: string; exit: string | null; name: string; qty: number; avgIn: number | null; avgOut: number | null;
  gross: number; charges: number; net: number; open: boolean; reason: string;
}
export interface RecapAccount {
  id: number; name: string; points: RecapPoint[];
  peak: RecapPoint | null; low: RecapPoint | null; final: number | null; gaveBack: number | null;
  won: number; lost: number; markers: RecapMarker[]; trades: RecapTrade[];
}
export interface RecapDay {
  day: string; today: string; live: boolean; marketOpen: boolean; recordingSince: string | null; asOf: string;
  accounts: RecapAccount[];
}
export interface RecapAccountRef { id: number; name: string; kind: 'algo' | 'manual'; active: boolean }

/** Where the page reads from: the backend, or (MOCK mode) saved scenarios. */
export interface RecapSource {
  accounts: (signal?: AbortSignal) => Promise<RecapAccountRef[]>;
  day: (day: string, ids: number[], signal?: AbortSignal) => Promise<RecapDay>;
}

export const recapApi: RecapSource = {
  accounts: async (signal) => (await getJson<{ accounts: RecapAccountRef[] }>(API_BASE, '/api/recap/accounts', signal)).accounts,
  day: (day, ids, signal) =>
    getJson<RecapDay>(API_BASE, `/api/recap?${new URLSearchParams({ day, accounts: ids.join(',') })}`, signal),
};
