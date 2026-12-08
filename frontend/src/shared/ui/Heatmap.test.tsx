// The heatmap's hover card rendered to markup: a traded day (date with weekday, net coloured, realised, charges,
// trades with won / lost), a holiday, a day without trades; and the calendar cells carry those numbers.
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { buildCalendar } from '../../apps/paper-trade/logic/calendar';
import { Heatmap, HeatTipCard, longDay } from './Heatmap';

describe('heatmap day card', () => {
  it('a traded day', () => {
    const out = renderToString(<HeatTipCard cell={{ date: '2026-11-30', level: 'up-4', title: '',
      detail: { net: 10315.16, realized: 10455.25, charges: 140.09, trades: 1, wins: 1, losses: 0 } }} />);
    expect(out).toContain('Mon, 30 Nov 2026');
    expect(out).toContain('+₹10,315.16');
    expect(out).toContain('heat-tip-net num up');
    expect(out).toContain('₹140.09');
    expect(out).toContain('1 won · 0 lost');
  });
  it('a loss, a holiday, a day without trades', () => {
    expect(renderToString(<HeatTipCard cell={{ date: '2026-11-26', level: 'down-2', title: '',
      detail: { net: -1649.17, realized: -1500, charges: 149.17, trades: 2 } }} />)).toContain('heat-tip-net num down');
    expect(renderToString(<HeatTipCard cell={{ date: '2026-12-25', level: 'off', title: '' }} />)).toContain('Market holiday');
    expect(renderToString(<HeatTipCard cell={{ date: '2026-12-02', level: 'empty', title: '' }} />)).toContain('No trades');
    expect(longDay('2026-12-08')).toBe('Tue, 8 Dec 2026');
  });
  it('calendar cells carry the day numbers', () => {
    const cal = buildCalendar('2026-11-30', '2026-12-04', [{ date: '2026-11-30', realized: 100, charges: 10, net: 90, trades: 1 }], [], '2026-12-04');
    const cell = cal.weeks.flat().find((c) => c?.date === '2026-11-30');
    expect(cell?.detail).toEqual({ net: 90, realized: 100, charges: 10, trades: 1, wins: undefined, losses: undefined });
  });
  it('cells are never disabled (a disabled button gets no hover), read-only ones say so with aria-disabled', () => {
    const cal = buildCalendar('2026-11-30', '2026-12-04', [{ date: '2026-11-30', realized: 100, charges: 10, net: 90, trades: 1 }], [], '2026-12-04');
    const readOnly = renderToString(<Heatmap weeks={cal.weeks} months={cal.months} />);
    expect(readOnly).not.toContain('disabled=""');
    expect(readOnly).toContain('aria-disabled="true"');
    const clickable = renderToString(<Heatmap weeks={cal.weeks} months={cal.months} onSelect={() => undefined} />);
    expect(clickable).not.toContain('aria-disabled');
  });
});
