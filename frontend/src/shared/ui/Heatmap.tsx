// GitHub-style calendar heatmap: one column per week, one row per weekday (Mon-Fri). Purely presentational:
// the caller decides each cell's level (see paper-trade/logic/calendar.ts). Colors come from the --heat-* tokens.
// Hover or keyboard focus on a day shows a card with its numbers (date, net, realised, charges, trades); the card is
// fixed to the viewport so the calendar's horizontal scroll box never clips it.
import { useState } from 'react';
import { createPortal } from 'react-dom';

export type HeatLevel =
  | 'empty' // trading day without data
  | 'off' // holiday
  | 'future'
  | 'up-1' | 'up-2' | 'up-3' | 'up-4'
  | 'down-1' | 'down-2' | 'down-3' | 'down-4';

/** A day's numbers for the hover card (days with trades). */
export interface HeatDetail { net: number; realized: number; charges: number; trades: number; wins?: number; losses?: number }

export interface HeatCell {
  date: string; // YYYY-MM-DD
  level: HeatLevel;
  title: string; // accessible label (screen readers), one line
  detail?: HeatDetail;
}

export interface HeatmapProps {
  weeks: (HeatCell | null)[][]; // weeks[w][d], d = 0 Mon .. 4 Fri; null = outside the range
  months: { label: string; week: number }[];
  selected?: string;
  onSelect?: (date: string) => void;
}

const DAYS = ['Mon', '', 'Wed', '', 'Fri'];
const WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const CARD_W = 220;

const inr = (n: number, sign = false) =>
  `${sign && n > 0 ? '+' : n < 0 ? '−' : ''}₹${Math.abs(n).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
/** "Mon, 30 Nov 2026" (the date string read in UTC, so no time zone shifts the day). */
export const longDay = (d: string) =>
  `${WD[new Date(Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10))).getUTCDay()]}, ${+d.slice(8, 10)} ${MON[+d.slice(5, 7) - 1]} ${d.slice(0, 4)}`;

interface Tip { cell: HeatCell; x: number; y: number; below: boolean }

export function Heatmap({ weeks, months, selected, onSelect }: HeatmapProps) {
  const [tip, setTip] = useState<Tip | null>(null);
  const show = (cell: HeatCell, el: HTMLElement) => {
    const r = el.getBoundingClientRect();
    const x = Math.min(Math.max(8, r.left + r.width / 2 - CARD_W / 2), window.innerWidth - CARD_W - 8);
    const below = r.top < 150; // no room above: open below the cell
    setTip({ cell, x, y: below ? r.bottom + 8 : r.top - 8, below });
  };
  const hide = () => setTip(null);
  return (
    <div className="heatmap" role="grid" aria-label="Calendar" onMouseLeave={hide}>
      <div className="heatmap-months" style={{ gridTemplateColumns: `repeat(${weeks.length}, var(--heat-cell))` }}>
        {months.map((m) => <span key={`${m.label}-${m.week}`} style={{ gridColumnStart: m.week + 1 }}>{m.label}</span>)}
      </div>
      <div className="heatmap-body">
        <div className="heatmap-days">{DAYS.map((d, i) => <span key={i}>{d}</span>)}</div>
        <div className="heatmap-grid" style={{ gridTemplateColumns: `repeat(${weeks.length}, var(--heat-cell))` }}>
          {weeks.flatMap((week, w) =>
            week.map((c, d) =>
              c ? (
                <button
                  key={c.date}
                  type="button"
                  className={`heat-cell h-${c.level}${selected === c.date ? ' sel' : ''}${tip?.cell.date === c.date ? ' hot' : ''}`}
                  style={{ gridColumn: w + 1, gridRow: d + 1 }}
                  aria-label={c.title}
                  aria-describedby={tip?.cell.date === c.date ? 'heat-tip' : undefined}
                  // not `disabled`: a disabled button gets no mouse events, so the day card would never open on a
                  // calendar without day clicks (the Algos reports). aria-disabled keeps it read-only for screen readers.
                  aria-disabled={!onSelect || c.level === 'future' ? true : undefined}
                  onMouseEnter={(e) => show(c, e.currentTarget)}
                  onFocus={(e) => show(c, e.currentTarget)}
                  onBlur={hide}
                  onClick={() => { if (onSelect && c.level !== 'future') onSelect(c.date); }}
                />
              ) : (
                <span key={`${w}-${d}`} style={{ gridColumn: w + 1, gridRow: d + 1 }} />
              ),
            ),
          )}
        </div>
      </div>
      <div className="heatmap-legend">
        <span>Loss</span>
        {(['down-4', 'down-3', 'down-2', 'down-1', 'empty', 'up-1', 'up-2', 'up-3', 'up-4'] as const).map((l) => (
          <i key={l} className={`heat-cell h-${l}`} />
        ))}
        <span>Profit</span>
        <i className="heat-cell h-off" /><span>Holiday</span>
      </div>
      {tip && createPortal(<HeatTip tip={tip} />, document.body)}
    </div>
  );
}

/** The hover card. Exported for the render test. */
export function HeatTipCard({ cell }: { cell: HeatCell }) {
  const x = cell.detail;
  const tone = !x || !x.net ? '' : x.net > 0 ? 'up' : 'down';
  return (
    <>
      <div className="heat-tip-date">{longDay(cell.date)}</div>
      {x ? (
        <>
          <div className={`heat-tip-net num ${tone}`}>{inr(x.net, true)}<span className="heat-tip-net-label">net</span></div>
          <dl className="heat-tip-rows">
            <dt>Realised</dt><dd className={`num ${x.realized > 0 ? 'up' : x.realized < 0 ? 'down' : ''}`}>{inr(x.realized, true)}</dd>
            <dt>Charges</dt><dd className="num">{inr(x.charges)}</dd>
            <dt>Trades</dt>
            <dd className="num">{x.trades}{x.wins != null && x.losses != null ? ` · ${x.wins} won · ${x.losses} lost` : ''}</dd>
          </dl>
        </>
      ) : (
        <div className="heat-tip-note">
          {cell.level === 'off' ? 'Market holiday' : cell.level === 'future' ? 'Not traded yet' : 'No trades'}
        </div>
      )}
    </>
  );
}

function HeatTip({ tip }: { tip: Tip }) {
  return (
    <div id="heat-tip" role="tooltip" className={`ds heat-tip${tip.below ? ' below' : ''}`}
      style={{ left: tip.x, top: tip.y, width: CARD_W }}>
      <HeatTipCard cell={tip.cell} />
    </div>
  );
}
