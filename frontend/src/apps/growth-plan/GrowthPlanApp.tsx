// Growth Plan: the plans home (cards with status, this month's progress and a plan-vs-actual sparkline), the new /
// edit plan drawer and each plan's detail page. Routes: #/growth-plan, /new, /:id, /:id/edit (anything else → home).
// The maths is logic/plan.ts (projection) and logic/tracker.ts (plan vs actual); a draft plan lives only in the drawer.
import { useCallback, useEffect, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ApiError } from '../../shared/api';
import { strategyApi, type Strategy } from '../../shared/strategy/api';
import { Alert, EmptyState } from '../../shared/ui';
import { planApi, type Plan } from './logic/api';
import { HOME, planPath, resolvePlanPath } from './logic/view';
import { PlanCard } from './PlanCard';
import { PlanDetail } from './PlanDetail';
import { PlanDrawer } from './PlanDrawer';
import { usePlanFactor, useTrackers } from './usePlans';
import './growth-plan.css';

export default function GrowthPlanApp() {
  const { pathname } = useLocation();
  const go = useNavigate();
  const route = resolvePlanPath(pathname);
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [archivedPlans, setArchived] = useState<Plan[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    const ctrl = new AbortController();
    Promise.all([planApi.list(false, ctrl.signal), planApi.list(true, ctrl.signal)])
      .then(([a, b]) => { setPlans(a); setArchived(b); setError(''); })
      .catch((e) => { if (e.name !== 'AbortError') setError(e instanceof ApiError ? e.message : 'Could not load your plans.'); });
    strategyApi.list(false, ctrl.signal).then(setStrategies).catch(() => undefined);
    return () => ctrl.abort();
  }, [version]);

  if (route.kind === 'redirect') return <Navigate to={route.to} replace />;
  const all = [...(plans ?? []), ...archivedPlans];
  const detail = route.kind === 'detail' ? all.find((p) => p.id === route.id) : null;
  const drawerPlan = route.kind === 'detail' && route.drawer === 'edit' ? detail ?? null : null;
  const drawerOpen = (route.kind === 'home' && route.drawer === 'new') || !!drawerPlan;
  const closeDrawer = () => go(route.kind === 'detail' ? planPath(route.id) : HOME);

  const drawer = (
    <PlanDrawer open={drawerOpen} plan={drawerPlan} strategies={strategies.filter((s) => !s.archivedAt)} onClose={closeDrawer}
      onSaved={(p, applied) => {
        setMessage(drawerPlan ? 'Saved.' : `Created “${p.name}”${applied ? ` and applied it to ${strategies.find((s) => s.id === applied)?.name}` : ''}.`);
        reload();
        go(planPath(p.id));
      }} />
  );

  if (route.kind === 'detail') {
    if (!plans) return <div className="ds gp">{error ? <Alert kind="error">{error}</Alert> : <p className="muted">Loading…</p>}</div>;
    if (!detail) return <div className="ds gp"><EmptyState>No plan #{route.id}. <a href={`#${HOME}`}>All plans</a></EmptyState></div>;
    return (
      <>
        <PlanDetail key={detail.id} plan={detail} strategies={strategies.filter((s) => !s.archivedAt)} message={message}
          onEdit={() => go(planPath(detail.id, true))}
          onChanged={(_p, msg) => { if (msg) setMessage(msg); reload(); }} />
        {drawer}
      </>
    );
  }
  return (
    <>
      <PlansHome plans={plans} archived={archivedPlans} showArchived={showArchived} setShowArchived={setShowArchived}
        error={error} onNew={() => go(`${HOME}/new`)}
        onUnarchive={async (p) => {
          try { await planApi.unarchive(p.id); setMessage(`“${p.name}” is back. Apply it to a strategy to track it again.`); reload(); }
          catch (e) { setError(e instanceof ApiError ? e.message : 'Unarchive failed.'); }
        }} message={message} />
      {drawer}
    </>
  );
}

export function PlansHome({ plans, archived, showArchived, setShowArchived, error, onNew, onUnarchive, message }: {
  plans: Plan[] | null; archived: Plan[]; showArchived: boolean; setShowArchived: (v: boolean) => void; error: string;
  onNew: () => void; onUnarchive: (p: Plan) => void; message: string;
}) {
  const { factor } = usePlanFactor();
  const ids = (plans ?? []).flatMap((p) => (p.appliedTo ?? []).map((s) => s.id));
  const trackers = useTrackers(ids);
  return (
    <div className="ds gp">
      <section className="card gp-home-head">
        <div>
          <h2 className="gp-name">Growth plans</h2>
          <span className="muted">A yearly target turned into monthly capital targets, tracked against a strategy's realized P&amp;L.</span>
        </div>
        <span className="gp-head-end">
          <label className="gp-toggle"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived</label>
          <button type="button" className="btn primary" onClick={onNew}>+ New plan</button>
        </span>
      </section>
      {error && <Alert kind="error">{error}</Alert>}
      {message && <Alert kind="info">{message}</Alert>}
      {!plans ? <p className="muted">Loading your plans…</p> : !plans.length && !(showArchived && archived.length) ? (
        <EmptyState>
          <p className="gp-empty-text">A growth plan turns a yearly target (say 24 %) into a target for every month, then shows how a
            strategy is doing against it: ahead, on track or behind.</p>
          <button type="button" className="btn primary" onClick={onNew}>Create your first plan</button>
        </EmptyState>
      ) : (
        <div className="gp-grid">
          {plans.map((p) => <PlanCard key={p.id} plan={p} trackers={trackers} factor={factor} />)}
          {showArchived && archived.map((p) => <PlanCard key={p.id} plan={p} trackers={{}} factor={factor} onUnarchive={onUnarchive} />)}
        </div>
      )}
    </div>
  );
}
