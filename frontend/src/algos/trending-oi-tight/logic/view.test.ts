import { describe, expect, it } from 'vitest';
import type { TightView } from '../../trending-oi/logic/api';
import { lossUsed, nearestText, stopName, timeStopText } from './view';

const base: TightView = {
  day: { pnl: 0, limit: 6000, halt: null }, week: { net: 0, limit: 10000, halt: null },
  riskPerTrade: 5000, protectAt: 8000, stops: [], nearest: null,
};

describe('tight overview helpers', () => {
  it('loss used: none in profit, tones at 60 % and 90 %', () => {
    expect(lossUsed(1200, 6000)).toEqual({ pct: 0, text: '0% of ₹6,000', tone: 'neutral' });
    expect(lossUsed(-3600, 6000).tone).toBe('warn');
    expect(lossUsed(-5400, 6000)).toEqual({ pct: 90, text: '90% of ₹6,000', tone: 'down' });
    expect(lossUsed(-9000, 6000).pct).toBe(100);
    expect(lossUsed(null, 10000).pct).toBe(0);
  });

  it('nearest stop and its name', () => {
    expect(nearestText(undefined)).toBe('–');
    expect(nearestText({ ...base, nearest: 'premium' })).toBe('Premium stop');
    expect(stopName('lock')).toBe('Lock stop');
  });

  it('time stop: the deadline until 0.5R, then off', () => {
    expect(timeStopText(base)).toBe('–');
    expect(timeStopText({ ...base, r: 102.85, timeStopAt: '11:03:10' })).toBe('exit at 11:03 unless 0.5R in favour');
    expect(timeStopText({ ...base, r: 102.85, timeStopAt: null })).toBe('off (0.5R reached)');
  });
});
