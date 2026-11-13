// A small plan-vs-actual sparkline (plain SVG, tokens for colours).
import { sparkPoints } from './logic/view';

export function Sparkline({ plan, actual, label }: { plan: number[]; actual: number[]; label: string }) {
  const [p, a] = sparkPoints([plan, actual], 120, 32);
  return (
    <svg className="gp-spark" viewBox="-1 -1 122 34" role="img" aria-label={label} preserveAspectRatio="none">
      <polyline points={p} className="gp-spark-plan" />
      {actual.length > 1 && <polyline points={a} className="gp-spark-actual" />}
    </svg>
  );
}
