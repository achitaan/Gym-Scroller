import type { Experiment } from "@/contracts";
import { shortDate } from "../dates";
import { displayUnit, formatNumber, useUnits } from "../units";
import { scale, ticks, useProbe, useWidth } from "./frame";

const mean = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;

/** Every observation as a dot, by arm, against the threshold that was fixed before the test began. */
export function ArmPlot({ experiment: e }: { experiment: Experiment }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const { system } = useUnits();
  const { k, unit, digits } = displayUnit(e.unit, system);
  const conv = (v: number) => v * k;
  const obs = e.observations ?? [];
  const base = obs.filter((o) => o.arm === "baseline").map((o) => conv(o.value));
  const test = obs.filter((o) => o.arm === "intervention").map((o) => conv(o.value));
  const sign = e.higher_is_better ? 1 : -1;
  const bar = base.length ? mean(base) + sign * conv(e.minimum_effect) : null;

  const all = [...base, ...test, ...(bar == null ? [] : [bar])];
  const pad = { l: 8, r: 8 };
  const span = Math.max(...all) - Math.min(...all) || Math.abs(all[0] ?? 1) * 0.1 || 1;
  const lo = Math.min(...all) - span * 0.12, hi = Math.max(...all) + span * 0.12;
  const x = scale(lo, hi, pad.l + 8, width - pad.r - 8);
  const stacked = (["baseline", "intervention"] as const).map((arm) => {
    const seen: number[] = [];
    return obs.filter((o) => o.arm === arm).map((o) => {
      const cx = x(conv(o.value));
      const level = seen.filter((s) => Math.abs(s - cx) < 11).length;
      seen.push(cx);
      return { o, cx, level };
    });
  });
  const rise = (i: number) => Math.max(0, ...stacked[i]!.map((d) => d.level)) * 11;
  const baseRow = 34 + 34 + rise(0);
  const rows = { baseline: baseRow, intervention: baseRow + 24 + 34 + rise(1) };
  const axisY = rows.intervention + 28;
  const placed = stacked.flat().map((d) => ({ ...d, cy: rows[d.o.arm] - d.level * 11 })).sort((a, b) => a.cx - b.cx);
  const probe = useProbe(placed.map((p) => p.cx));
  const sel = probe.at == null ? null : placed[probe.at]!;

  if (obs.length === 0) return <p className="muted">No sessions counted yet. They appear here as you log them in Hevy.</p>;

  const average = (xs: number[]) => `${formatNumber(mean(xs), digits)} ${unit}`;
  const summary = [
    `${e.metric_label}.`,
    base.length ? `${base.length} baseline ${base.length === 1 ? "session" : "sessions"}, average ${average(base)}.` : "No baseline sessions.",
    test.length ? `${test.length} test ${test.length === 1 ? "session" : "sessions"}, average ${average(test)}.` : "No test sessions yet.",
    bar != null ? `The dashed line is at ${formatNumber(bar, digits)} ${unit}.` : "",
    "The table below lists every session.",
  ].filter(Boolean).join(" ");
  return (
    <figure className="chart" ref={ref}>
      <div className="plot">
        <svg width={width} height={axisY + 40} role="img" aria-label={summary} {...probe.props}>
          {ticks(lo, hi, width > 600 ? 7 : 4).map((v) => (
            <g key={v}>
              <line x1={x(v)} x2={x(v)} y1={34} y2={axisY} stroke="var(--rule)" />
              <text x={x(v)} y={axisY + 18} textAnchor="middle" className="tick">{v}</text>
            </g>
          ))}
          <text x={width - 8} y={axisY + 35} textAnchor="end" className="tick">{e.metric_label}, {unit}</text>
          {bar != null && (
            <g>
              <rect x={sign > 0 ? x(bar) : pad.l} width={Math.max(0, sign > 0 ? width - pad.r - x(bar) : x(bar) - pad.l)} y={34} height={axisY - 34} fill="var(--band)" />
              <line x1={x(bar)} x2={x(bar)} y1={24} y2={axisY} stroke="var(--ink)" strokeWidth="2" strokeDasharray="5 4" />
              <text x={x(bar) + (x(bar) > width / 2 ? -7 : 7)} y={16} textAnchor={x(bar) > width / 2 ? "end" : "start"} className="mark-label">Baseline average {sign > 0 ? "plus" : "minus"} {formatNumber(conv(e.minimum_effect), digits)} {unit}</text>
            </g>
          )}
          {(["baseline", "intervention"] as const).map((arm) => {
            const vs = arm === "baseline" ? base : test;
            const cy = rows[arm];
            return (
              <g key={arm}>
                <text x={pad.l} y={arm === "baseline" ? 50 : rows.baseline + 40} className="mark-label halo">{arm === "baseline" ? "Baseline" : "Test"}</text>
                <line x1={pad.l} x2={width - pad.r} y1={cy} y2={cy} stroke="var(--rule-strong)" />
                {vs.length > 0 && <line x1={x(mean(vs))} x2={x(mean(vs))} y1={cy + 7} y2={cy + 20} stroke="var(--ink)" strokeWidth="4" />}
              </g>
            );
          })}
          {placed.map((p, i) => (
            <circle key={i} cx={p.cx} cy={p.cy} r={probe.at === i ? 7 : 5} fill={p.o.arm === "baseline" ? "var(--bg)" : "var(--ink)"} stroke="var(--ink)" strokeWidth="2" />
          ))}
        </svg>
        {sel && (
          <div className="tip" role="status" style={{ left: Math.min(width - 170, Math.max(0, sel.cx - 85)), top: sel.cy + 14 }}>
            <strong className="num">{formatNumber(conv(sel.o.value), digits)} {unit}</strong>
            <span>{sel.o.arm === "baseline" ? "Baseline" : "Test"}, {shortDate(sel.o.day)}</span>
          </div>
        )}
      </div>
      <figcaption className="legend">
        <span><svg width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="5" fill="none" stroke="var(--ink)" strokeWidth="2" /></svg>Baseline session</span>
        <span><svg width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="6" fill="var(--ink)" /></svg>Test session</span>
        <span><svg width="6" height="14" aria-hidden="true"><path d="M3 0v14" stroke="var(--ink)" strokeWidth="4" /></svg>Average</span>
      </figcaption>
    </figure>
  );
}
