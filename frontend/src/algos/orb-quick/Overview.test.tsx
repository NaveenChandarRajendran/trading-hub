// The ORB Quick Overview panel rendered to markup: a day with no session (or null, no slots) shows a note instead of
// crashing; a trading day shows the OR, both trades with their "Why", the open trade's target / stop / best, the closed
// trade with its exit reason and P&L. Helpers: OR window, strike text, reason tones.
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { orWindow, reasonTone, strikeText, type QuickOverview } from './logic/view';
import { OrbQuickOverviewView } from './Overview';

const settings = { orMinutes: 15, breakoutBufferPts: 5, targetPts: 20, stopPts: 10, maxTrades: 2, strikeOffset: 1, lots: 4, dayLossStopPct: 2, squareOff: '15:25' };
const empty: QuickOverview = {
  asOf: '2026-12-05T23:45:00+05:30', spot: null, expiry: null, dayOpen: null, mode: 'paper', stale: false, halted: false,
  tokenExpired: false, or: null, slots: [], open: [], closed: [], trades: 0, settings, funds: null,
};

describe('ORB Quick overview', () => {
  it('helpers', () => {
    expect(orWindow(15)).toBe('09:15–09:29');
    expect([strikeText(1), strikeText(0)]).toEqual(['1 ITM', 'ATM']);
    expect([reasonTone('target'), reasonTone('stop'), reasonTone('15:25')]).toEqual(['up', 'down', 'neutral']);
  });

  it('a day with no session shows a note', () => {
    const out = renderToString(<OrbQuickOverviewView d={empty} />);
    expect(out).toContain('No ORB Quick session today');
    expect(out).toContain('No range today.');
    expect(out).toContain('No trades today.');
  });

  it('a trading day: OR, both trades with the why, the open reversal and the closed breakout', () => {
    const d: QuickOverview = {
      ...empty, spot: 24000, dayOpen: 24010, expiry: '2026-12-08', trades: 2,
      or: { minutes: 15, high: 24050, low: 23950, done: true },
      slots: [
        { key: 'breakout', name: 'Breakout', status: 'done', reason: 'closed: stop' },
        { key: 'reversal', name: 'Reversal', status: 'in trade', reason: 'the 09:32 candle closed 24,000 back inside the OR' },
      ],
      open: [{ trade: 'reversal', name: 'Reversal', side: 'PE', strike: 24050, lots: 4, qty: 260, entryAt: '09:33',
        entrySpot: 24000, entryPrice: 140.05, target: 160.05, stop: 130.05, best: 150, ltp: 148, pnl: 2067, pointsNow: 0 }],
      closed: [{ trade: 'breakout', name: 'Breakout', side: 'CE', strike: 24000, lots: 4, qty: 260, entryAt: '09:32',
        entrySpot: 24060, entryPrice: 120.05, best: 121, exitAt: '09:32', exitSpot: 24030, exitPrice: 109.95, exitReason: 'stop',
        premiumPts: -10.1, points: -30, pnl: -2626, charges: 95.2, net: -2721.2 }],
    };
    const out = renderToString(<OrbQuickOverviewView d={d} />);
    expect(out).not.toContain('No ORB Quick session today');
    expect(out).toContain('locked');
    expect(out).toContain('back inside the OR');
    expect(out).toContain('160.05');
    expect(out).toContain('130.05');
    expect(out).toContain('-10.10');
    expect(out).toContain('2 / 2');
    expect(out).toContain('close ≥ high + <!-- -->5<!-- --> → CE');
  });
});
