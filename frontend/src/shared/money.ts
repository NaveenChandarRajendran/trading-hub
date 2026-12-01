// Rupee and percent formatting shared by pages (pure). Tables: whole rupees with Indian grouping (₹1,24,000).
// Tiles and cards: compact (₹85,000 under a lakh, ₹1.24 L, ₹1.05 Cr). Percentages: 2 decimals.
const group = (v: number) => Math.round(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
const sign = (v: number, signed: boolean) => (v < 0 ? '−' : signed && v > 0 ? '+' : '');

/** ₹1,24,000 (whole rupees, Indian grouping); "−₹" for a loss; "+" when `signed`. */
export const rupeesWhole = (v: number | null | undefined, signed = false) =>
  v == null || !Number.isFinite(v) ? '–' : `${sign(Math.round(v), signed)}₹${group(Math.abs(v))}`;

/** ₹85,000 · ₹1.24 L · ₹1.05 Cr (lakh / crore with 2 decimals). */
export function rupeesCompact(v: number | null | undefined, signed = false): string {
  if (v == null || !Number.isFinite(v)) return '–';
  const a = Math.abs(v);
  const s = sign(v, signed);
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(2)} L`;
  return `${s}₹${group(a)}`;
}

/** A fraction as a percent with 2 decimals: 0.0181 → "1.81%" ("+1.81%" when signed). */
export const pct2 = (x: number | null | undefined, signed = false) =>
  x == null || !Number.isFinite(x) ? '–' : `${sign(x, signed)}${Math.abs(x * 100).toFixed(2)}%`;
