// Data hooks for the Growth Plan pages: the per-user On-track factor (cached for the session) and the tracker inputs of
// a set of strategies (one /api/strategies/{id}/plan call each).
import { useEffect, useState } from 'react';
import { planApi, type TrackerData } from './logic/api';
import { DEFAULT_ON_TRACK_FACTOR } from './logic/tracker';

let factorCache: Promise<number> | null = null;
const listeners = new Set<(f: number) => void>();

/** The per-user On-track factor (default 0.5) and a save that updates every page using it. */
export function usePlanFactor() {
  const [factor, setFactor] = useState(DEFAULT_ON_TRACK_FACTOR);
  useEffect(() => {
    factorCache ??= planApi.settings().then((s) => s.onTrackFactor).catch(() => DEFAULT_ON_TRACK_FACTOR);
    let live = true;
    factorCache.then((f) => { if (live) setFactor(f); });
    listeners.add(setFactor);
    return () => { live = false; listeners.delete(setFactor); };
  }, []);
  const save = async (f: number) => {
    const r = await planApi.saveSettings(f);
    factorCache = Promise.resolve(r.onTrackFactor);
    listeners.forEach((l) => l(r.onTrackFactor));
  };
  return { factor, save };
}

export type TrackerState = TrackerData | 'error' | undefined; // undefined = loading

/** Tracker inputs per strategy id; `version` re-reads them. */
export function useTrackers(ids: number[], version = 0): Record<number, TrackerState> {
  const [map, setMap] = useState<Record<number, TrackerState>>({});
  const key = [...new Set(ids)].sort((a, b) => a - b).join(',');
  useEffect(() => {
    if (!key) { setMap({}); return; }
    const ctrl = new AbortController();
    const wanted = key.split(',').map(Number);
    setMap((m) => Object.fromEntries(wanted.map((id) => [id, m[id]])));
    for (const id of wanted) {
      planApi.tracker(id, ctrl.signal).then((d) => setMap((m) => ({ ...m, [id]: d })))
        .catch((e) => { if (e.name !== 'AbortError') setMap((m) => ({ ...m, [id]: 'error' })); });
    }
    return () => ctrl.abort();
  }, [key, version]);
  return map;
}
