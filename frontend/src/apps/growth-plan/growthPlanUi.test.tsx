// The Growth Plan screens rendered to markup (react-dom/server: no browser needed): the home lists saved plans only
// (no draft leaks), Show archived, the "+N" chip, the strategy switcher, and Delete only inside its confirmation.
import type { ReactElement } from 'react';
import { renderToString } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { PlansHome } from './GrowthPlanApp';
import type { Plan } from './logic/api';
import { PlanCard } from './PlanCard';
import { PlanDetail } from './PlanDetail';
import { PlanDrawer } from './PlanDrawer';

const plan = (id: number, name: string, more: Partial<Plan> = {}): Plan => ({
  id, name, yearlyPct: 24, method: 'compounded', initialCapital: 500000, startMonth: '2026-04', years: 5,
  createdAt: '2026-04-01T09:00:00+05:30', archivedAt: null, appliedTo: [], usedBefore: [], ...more });
const html = (el: ReactElement) => renderToString(<MemoryRouter>{el}</MemoryRouter>);
const noop = () => undefined;

describe('plans home', () => {
  const saved = [plan(1, 'Retire by 50'), plan(2, 'Options 30%', { yearlyPct: 30, method: 'simple' })];
  const archived = [plan(3, 'Old plan', { archivedAt: '2026-10-01T10:00:00+05:30' })];
  it('lists saved plans only; the drawer adds nothing until a plan is saved', () => {
    const out = html(<><PlansHome plans={saved} archived={archived} showArchived={false} setShowArchived={noop} error="" onNew={noop}
      onUnarchive={noop} message="" /><PlanDrawer open={false} plan={null} strategies={[]} onClose={noop} onSaved={noop} /></>);
    expect(out).toContain('Retire by 50');
    expect(out).toContain('30% a year · simple (2.50%/month)');
    expect(out).not.toContain('Old plan');
    expect(out).not.toContain('My growth plan'); // the drawer's default draft name never shows outside it
    expect(out).not.toContain('5 years →');
  });
  it('Show archived adds archived cards, greyed and read-only', () => {
    const out = html(<PlansHome plans={saved} archived={archived} showArchived setShowArchived={noop} error="" onNew={noop} onUnarchive={noop} message="" />);
    expect(out).toContain('Old plan');
    expect(out).toContain('gp-card archived');
    expect(out).toContain('Old plan (archived)');
  });
  it('empty state', () => {
    const out = html(<PlansHome plans={[]} archived={[]} showArchived={false} setShowArchived={noop} error="" onNew={noop} onUnarchive={noop} message="" />);
    expect(out).toContain('Create your first plan');
  });
});

describe('several linked strategies', () => {
  const linked = plan(5, 'Three ways', { appliedTo: [{ id: 11, name: 'IC Monthly Delta' }, { id: 12, name: 'Manual' }, { id: 13, name: 'Scalper' }] });
  it('the card shows the first-applied strategy and "+2"', () => {
    const out = html(<PlanCard plan={linked} trackers={{}} factor={0.5} />);
    expect(out).toContain('IC Monthly Delta');
    expect(out).toContain('+2');
    expect(out).toContain('2 more linked strategies');
    expect(out).not.toContain('Not applied');
  });
  it('the detail page has a strategy switcher with every linked strategy', () => {
    const out = html(<PlanDetail plan={linked} strategies={[]} onChanged={noop} onEdit={noop} message="" />);
    const select = out.slice(out.indexOf('Strategy<select'), out.indexOf('</select>', out.indexOf('Strategy<select')));
    expect(select).toContain('>IC Monthly Delta<');
    expect(select).toContain('>Manual<');
    expect(select).toContain('>Scalper<');
  });
  it('a plan with no strategy: "Not applied" and the Apply empty state', () => {
    expect(html(<PlanCard plan={plan(6, 'Solo')} trackers={{}} factor={0.5} />)).toContain('Not applied');
    const out = html(<PlanDetail plan={plan(6, 'Solo')} strategies={[]} onChanged={noop} onEdit={noop} message="" />);
    expect(out).toContain('Apply to a strategy');
  });
});

describe('delete', () => {
  it('is only inside the confirmation dialog, never a direct button', () => {
    const out = html(<PlanDetail plan={plan(7, 'Keep me')} strategies={[]} onChanged={noop} onEdit={noop} message="" />);
    expect(out).not.toContain('Delete plan'); // the dialog is closed: no delete action on the page
    expect(out).toContain('aria-label="Plan actions"'); // Delete… sits in the ⋯ menu, which opens the dialog
  });
});
