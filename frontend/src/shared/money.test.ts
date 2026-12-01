import { describe, expect, it } from 'vitest';
import { pct2, rupeesCompact, rupeesWhole } from './money';

describe('money', () => {
  it('whole rupees with Indian grouping, no decimals', () => {
    expect(rupeesWhole(124000)).toBe('₹1,24,000');
    expect(rupeesWhole(124000.6)).toBe('₹1,24,001');
    expect(rupeesWhole(-18625.75)).toBe('−₹18,626');
    expect(rupeesWhole(2100, true)).toBe('+₹2,100');
    expect(rupeesWhole(0, true)).toBe('₹0');
    expect(rupeesWhole(null)).toBe('–');
  });
  it('compact: thousands, lakhs, crores', () => {
    expect(rupeesCompact(85000)).toBe('₹85,000');
    expect(rupeesCompact(99999.4)).toBe('₹99,999');
    expect(rupeesCompact(100000)).toBe('₹1.00 L');
    expect(rupeesCompact(124000)).toBe('₹1.24 L');
    expect(rupeesCompact(293000)).toBe('₹2.93 L');
    expect(rupeesCompact(10500000)).toBe('₹1.05 Cr');
    expect(rupeesCompact(-250000, true)).toBe('−₹2.50 L');
    expect(rupeesCompact(38200, true)).toBe('+₹38,200');
  });
  it('percent with 2 decimals', () => {
    expect(pct2(0.0181)).toBe('1.81%');
    expect(pct2(0.26824)).toBe('26.82%');
    expect(pct2(-0.004, true)).toBe('−0.40%');
    expect(pct2(0.0195, true)).toBe('+1.95%');
  });
});
