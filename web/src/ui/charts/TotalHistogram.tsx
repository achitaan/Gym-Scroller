import type { MeetPlan } from "@/contracts";
import { useUnits } from "../units";
import { percent } from "../words";
import { scale, ticks, useProbe, useWidth } from "./frame";

/** Totals only move in 2.5 kg steps, so bars narrower than 5 kg would show the rounding and not the spread. */
const STEP_KG = 5;
function regroup(bins: [number, number][], count: number): [number, number][] {
  if (!bins.length) return bins;
  const first = bins[0]![0];
  const step = Math.ceil(Math.max(STEP_KG, (bins.at(-1)![0] - first) / count) / STEP_KG) * STEP_KG;
  const origin = Math.floor(first / step) * step;
  const sums = new Map<number, number>();
  for (const [t, p] of bins) {
    const i = Math.floor((t - origin) / step);
    sums.set(i, (sums.get(i) ?? 0) + p);
  }
  return [...sums].sort((a, b) => a[0] - b[0]).map(([i, p]) => [origin + (i + 0.5) * step, p]);
}

export function TotalHistogram({ plan }: { plan: MeetPlan }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const { toDisplay, weight, weightUnit } = useUnits();
  const all = plan.histogram as unknown as [number, number][];
  const bins = regroup(all.filter(([t]) => t > 0), width > 600 ? 18 : 12);
  const bombed = all.filter(([t]) => t <= 0).reduce((s, [, p]) => s + p, 0);
  const low = Math.max(plan.total_p10_kg, bins[0]?.[0] ?? 0);
  const height = 210, base = height - 30, top = 36;
  const totals = bins.map((b) => b[0]);
  const gap = totals.length > 1 ? Math.min(...totals.slice(1).map((t, i) => t - totals[i]!)) : STEP_KG;
  const lo = Math.min(...totals) - gap, hi = Math.max(...totals, plan.total_p90_kg) + gap;
  const x = scale(lo, hi, 4, width - 4);
  const maxP = Math.max(...bins.map((b) => b[1]), 1e-9);
  const y = scale(0, maxP, base, top);
  const bw = Math.max(1, Math.min(40, x(lo + gap) - x(lo) - 2));
  const probe = useProbe(totals.map(x));
  const sel = probe.at == null ? null : bins[probe.at]!;
  const inRange = (t: number) => t + gap / 2 >= plan.total_p10_kg && t - gap / 2 <= plan.total_p90_kg;

  if (!bins.length) return <p className="muted">Every simulated meet ends without a total.</p>;
  return (
    <figure className="chart" ref={ref}>
      <div className="plot">
        <svg width={width} height={height} role="img" aria-label={`Simulated totals. Middle ${weight(plan.total_p50_kg)}, eight in ten between ${weight(low)} and ${weight(plan.total_p90_kg)}.`} {...probe.props}>
          {bins.map(([t, p], i) => (
            <rect key={i} x={x(t) - bw / 2} width={bw} y={y(p)} height={Math.max(0.5, base - y(p))} rx={bw > 8 ? 2 : 0} fill={probe.at === i ? "var(--ink)" : inRange(t) ? "var(--ink-2)" : "var(--rule-strong)"} opacity={inRange(t) || probe.at === i ? 1 : 0.55} />
          ))}
          <line x1={0} x2={width} y1={base} y2={base} stroke="var(--rule-strong)" />
          <line x1={x(plan.total_p50_kg)} x2={x(plan.total_p50_kg)} y1={20} y2={base} stroke="var(--ink)" strokeWidth="2" />
          <text x={x(plan.total_p50_kg)} y={13} textAnchor={x(plan.total_p50_kg) > width - 70 ? "end" : "middle"} className="mark-label">Middle {weight(plan.total_p50_kg)}</text>
          {ticks(toDisplay(lo), toDisplay(hi), width > 600 ? 8 : 4).map((v) => {
            const px = scale(toDisplay(lo), toDisplay(hi), 4, width - 4)(v);
            return px > 14 && px < width - 14 && <text key={v} x={px} y={height - 10} textAnchor="middle" className="tick">{v}</text>;
          })}
        </svg>
        {sel && (
          <div className="tip" role="status" style={{ left: Math.min(width - 150, Math.max(0, x(sel[0]) - 75)), top: -34 }}>
            <strong className="num">{weight(sel[0] - gap / 2)} to {weight(sel[0] + gap / 2)}</strong>
            <span>{percent(sel[1])} of simulated meets</span>
          </div>
        )}
      </div>
      <figcaption className="quiet">The stronger bars hold the middle 80% of simulated totals, in {weightUnit}.{bombed > 0 && ` The ${percent(bombed)} of meets that end without a total are not drawn.`}</figcaption>
    </figure>
  );
}
