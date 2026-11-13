// New / edit plan drawer (right side, Radix Dialog wrapper). The draft lives only in this component's state: closing
// it drops it, and the home / detail pages only ever show saved plans. Live preview: the 5-year plan curve and the end
// capital, from logic/plan.ts.
import { useEffect, useMemo, useState } from 'react';
import { ApiError } from '../../shared/api';
import { pct2, rupeesCompact } from '../../shared/money';
import type { Strategy } from '../../shared/strategy/api';
import { Dialog, Segmented } from '../../shared/ui';
import { planApi, type Plan } from './logic/api';
import { addMonths, monthLabel, type Method } from './logic/plan';
import { explainer, preview, validate } from './logic/view';

const METHODS = [{ value: 'compounded', label: 'Compounded' }, { value: 'simple', label: 'Simple' }] as const;
const CAPITALS = [{ value: '100000', label: '₹1L' }, { value: '500000', label: '₹5L' }, { value: 'custom', label: 'Custom' }] as const;
type CapPick = (typeof CAPITALS)[number]['value'];

const thisMonth = () => { const d = new Date(Date.now() + 5.5 * 3_600_000); return d.toISOString().slice(0, 7); };

interface Form { name: string; yearlyPct: string; method: Method; cap: CapPick; custom: string; startMonth: string; strategyId: string }
const blank = (): Form => ({ name: 'My growth plan', yearlyPct: '24', method: 'compounded', cap: '100000', custom: '', startMonth: addMonths(thisMonth(), 1), strategyId: '' });
const fromPlan = (p: Plan): Form => ({ name: p.name, yearlyPct: String(p.yearlyPct), method: p.method,
  cap: p.initialCapital === 100000 ? '100000' : p.initialCapital === 500000 ? '500000' : 'custom', custom: String(p.initialCapital),
  startMonth: p.startMonth, strategyId: '' });
const capitalOf = (f: Form) => Number(f.cap === 'custom' ? f.custom : f.cap);

export function PlanDrawer({ open, plan, strategies, onClose, onSaved }: {
  open: boolean;
  plan: Plan | null; // null = a new plan
  strategies: Strategy[];
  onClose: () => void;
  onSaved: (p: Plan, appliedTo: number | null) => void;
}) {
  const [f, setF] = useState<Form>(blank);
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  useEffect(() => { if (open) { setF(plan ? fromPlan(plan) : blank()); setTouched(false); setErr(''); } }, [open, plan]);

  const capital = capitalOf(f);
  const errors = validate({ name: f.name, yearlyPct: f.yearlyPct, capital, startMonth: f.startMonth });
  const pv = useMemo(() => preview(capital, Number(f.yearlyPct), f.method, f.startMonth), [capital, f.yearlyPct, f.method, f.startMonth]);
  const months = useMemo(() => {
    const now = thisMonth();
    const list = Array.from({ length: 37 }, (_, i) => addMonths(now, i - 12));
    return f.startMonth && !list.includes(f.startMonth) ? [f.startMonth, ...list] : list;
  }, [f.startMonth]);
  const set = (patch: Partial<Form>) => setF((x) => ({ ...x, ...patch }));
  const show = (k: string) => (touched || k === 'name' ? errors[k] : '');

  const submit = async () => {
    setTouched(true);
    if (Object.keys(errors).length) return;
    setBusy(true);
    setErr('');
    const body = { name: f.name.trim(), yearlyPct: Number(f.yearlyPct), method: f.method, initialCapital: capital, startMonth: f.startMonth };
    try {
      const saved = plan ? await planApi.edit(plan.id, body) : await planApi.create({ ...body, years: 5 });
      let applied: number | null = null;
      if (!plan && f.strategyId) {
        try { await planApi.apply(Number(f.strategyId), saved.id); applied = Number(f.strategyId); } catch (e) {
          setErr(`The plan was created, but applying it failed: ${e instanceof ApiError ? e.message : 'try again from the plan'}`);
        }
      }
      onSaved(saved, applied);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Saving failed.');
    } finally { setBusy(false); }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }} title={plan ? `Edit “${plan.name}”` : 'New growth plan'} className="gp-drawer"
      description={plan ? 'Changes apply to every strategy using this plan.' : 'A yearly target turned into monthly capital targets.'}>
      <form className="gp-form" onSubmit={(e) => { e.preventDefault(); void submit(); }} noValidate>
        <label className="field">Name
          <input value={f.name} maxLength={60} onChange={(e) => set({ name: e.target.value })} aria-invalid={!!show('name')} />
          {show('name') && <span className="gp-err">{show('name')}</span>}
        </label>
        <label className="field">Yearly target %
          <input className="num" inputMode="decimal" value={f.yearlyPct} onChange={(e) => set({ yearlyPct: e.target.value })} aria-invalid={!!show('yearlyPct')} />
          {show('yearlyPct') && <span className="gp-err">{show('yearlyPct')}</span>}
        </label>
        <div className="field">Initial capital
          <span className="gp-cap">
            <Segmented label="Initial capital" options={CAPITALS} value={f.cap} onChange={(v) => set({ cap: v })} />
            {f.cap === 'custom' && <input className="num gp-num" inputMode="numeric" placeholder="₹" value={f.custom} aria-label="Custom capital"
              onChange={(e) => set({ custom: e.target.value.replace(/[^\d.]/g, '') })} />}
          </span>
          {show('capital') && <span className="gp-err">{show('capital')}</span>}
        </div>
        <label className="field">Start month
          <select value={f.startMonth} onChange={(e) => set({ startMonth: e.target.value })}>
            {months.map((m) => <option key={m} value={m}>{monthLabel(m)}</option>)}
          </select>
        </label>
        <div className="field">Method
          <Segmented label="Method" options={METHODS} value={f.method} onChange={(v) => set({ method: v })} />
        </div>
        {Number(f.yearlyPct) > 0 && <p className="muted gp-explain">{explainer(Number(f.yearlyPct))}</p>}

        <div className="gp-preview" aria-live="polite">
          {pv ? (
            <>
              <PreviewCurve values={pv.values} />
              <span className="gp-preview-end">5 years → <b className="num">{rupeesCompact(pv.end)}</b>
                <span className="muted"> · {pct2(pv.monthly)} a month from {monthLabel(f.startMonth)}</span></span>
            </>
          ) : <span className="muted">The preview appears once the numbers are valid.</span>}
        </div>

        {!plan && (
          <label className="field">Apply to strategy <span className="muted">(optional)</span>
            <select value={f.strategyId} onChange={(e) => set({ strategyId: e.target.value })}>
              <option value="">— not now —</option>
              {strategies.map((s) => <option key={s.id} value={s.id}>{s.name} · {rupeesCompact(s.capital)}</option>)}
            </select>
          </label>
        )}
        {err && <p className="down gp-small">{err}</p>}
        <div className="gp-form-actions">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>{plan ? 'Save changes' : 'Create plan'}</button>
        </div>
      </form>
    </Dialog>
  );
}

function PreviewCurve({ values }: { values: number[] }) {
  const w = 400, h = 110;
  const lo = Math.min(...values), hi = Math.max(...values);
  const pts = values.map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(h - ((v - lo) / (hi - lo || 1)) * (h - 8) - 4).toFixed(1)}`);
  return (
    <svg className="gp-preview-svg" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label="5-year plan curve">
      <polygon points={`0,${h} ${pts.join(' ')} ${w},${h}`} className="gp-preview-area" />
      <polyline points={pts.join(' ')} className="gp-preview-line" />
      {[1, 2, 3, 4].map((y) => <line key={y} x1={(y * 12 / 60) * w} x2={(y * 12 / 60) * w} y1={0} y2={h} className="gp-preview-year" />)}
    </svg>
  );
}
