// The ORB Overview panel rendered to markup: a day with no ORB session (weekend / holiday: the backend sends ors {} and
// no setups) must show a note, not crash the app (it once left a blank screen), and a normal day still renders.
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { OrbOverview } from './logic/view';
import { OrbOverviewView } from './Overview';

const settings = { orSizePct: 0.5, entryBefore: '14:30', retestWithinMin: 30, squareOff: '15:25', lots: 1, dayLossStopPct: 2 };
const weekend: OrbOverview = {
  asOf: '2026-12-05T23:45:00+05:30', spot: null, expiry: null, dayOpen: null, mode: 'paper', stale: false, tokenExpired: false,
  ors: {}, setups: [], open: [], closed: [], trades: 0, settings, funds: null,
};

describe('ORB overview', () => {
  it('a day with no session shows a note instead of crashing', () => {
    const out = renderToString(<OrbOverviewView d={weekend} />);
    expect(out).toContain('No ORB session today');
    expect(out).toContain('No range today.');
    expect(out).toContain('No setups today.');
    expect(out).toContain('No open position.');
  });
  it('a trading day renders the ranges and setups', () => {
    const range = (minutes: number) => ({ minutes, high: 24120, low: 24000, sizePct: 0.5, done: true });
    const day: OrbOverview = {
      ...weekend, spot: 24050, dayOpen: 24010, ors: { 5: range(5), 30: range(30), 60: range(60) },
      setups: [{ key: 'b60', name: '60m Breakout', orMin: 60, status: 'waiting', reason: 'waiting for a close outside' }],
    } as OrbOverview;
    const out = renderToString(<OrbOverviewView d={day} />);
    expect(out).not.toContain('No ORB session today');
    expect(out).toContain('60m Breakout');
    expect(out).toContain('locked');
  });
});
