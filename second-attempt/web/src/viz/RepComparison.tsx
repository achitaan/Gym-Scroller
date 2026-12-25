import { useMemo, useState, type PointerEvent } from "react";
import type { SetAnalysis } from "@/contracts";
import { linePath, tickDigits, ticks, timeShareAtHeight } from "./math";
import { signed } from "./VelocityTrace";
import { useWidth } from "./useSize";
import "./viz.css";

const PAD = { left: 36, right: 12, top: 26, bottom: 34 };

/** The best rep against this one, joined where time warping matched them. */
export function RepComparison({ analysis, height = 240 }: { analysis: SetAnalysis; height?: number }) {
  const cmp = analysis.comparison!;
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const subject = analysis.reps.find((r) => r.index === cmp.subject_rep);
  const [lo, hi] = useMemo(() => {
    const all = [...cmp.reference_velocity, ...cmp.subject_velocity].filter((v): v is number => v != null);
    const min = Math.min(0, ...all);
    const max = Math.max(0, ...all);
    return [min, max + (max - min) * 0.08 || 1];
  }, [cmp]);
  const plotW = Math.max(1, width - PAD.left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (pct: number) => PAD.left + (pct / 100) * plotW;
  const y = (v: number) => PAD.top + ((hi - v) / (hi - lo)) * plotH;
  const curve = (vals: (number | null)[]) => {
    const parts: string[] = [];
    let run: [number, number][] = [];
    vals.forEach((v, i) => {
      if (v != null) run.push([x(cmp.grid[i]!), y(v)]);
      if ((v == null || i === vals.length - 1) && run.length) {
        parts.push(linePath(run));
        run = [];
      }
    });
    return parts.join("");
  };
  const sigma = cmp.subject_velocity.flatMap((v, i) => {
    const s = cmp.velocity_sigma[i];
    return v == null || s == null ? [] : [{ x: x(cmp.grid[i]!), hi: y(v + s), lo: y(v - s) }];
  });
  const links = (cmp.dtw_path as [number, number][]).filter((_, i) => i % 6 === 0);
  const levels = ticks(lo, hi, 4);
  const digits = tickDigits(levels);
  const pct = cmp.diverges_at.value;
  const splitX = pct != null && subject ? timeShareAtHeight(analysis.trajectory, subject, pct) : null;
  const at = (vals: (number | null)[], i: number) => (vals[i] == null ? "no data" : `${signed(vals[i]!)} m/s`);
  const move = (e: PointerEvent<SVGSVGElement>) => {
    const share = ((e.clientX - e.currentTarget.getBoundingClientRect().left - PAD.left) / plotW) * 100;
    let best = 0;
    cmp.grid.forEach((g, i) => { if (Math.abs(g - share) < Math.abs(cmp.grid[best]! - share)) best = i; });
    setHover(best);
  };

  return (
    <div className="viz viz-compare" ref={ref}>
      <div className="viz-legend">
        <span><i className="viz-swatch viz-swatch-ref" />{cmp.reference_label}{hover != null && <b>{at(cmp.reference_velocity, hover)}</b>}</span>
        <span><i className="viz-swatch viz-swatch-sub" />Rep {cmp.subject_rep}{hover != null && <b>{at(cmp.subject_velocity, hover)}</b>}</span>
      </div>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={cmp.summary} onPointerMove={move} onPointerDown={move} onPointerLeave={() => setHover(null)}>
          {levels.map((v) => (
            <g key={v}>
              <line className={v === 0 ? "viz-zero" : "viz-grid"} x1={PAD.left} x2={width - PAD.right} y1={y(v)} y2={y(v)} />
              <text className="viz-tick" x={PAD.left - 6} y={y(v)} dy="0.32em" textAnchor="end">{signed(v, digits)}</text>
            </g>
          ))}
          {[0, 50, 100].map((p) => (
            <text key={p} className="viz-tick" x={x(p)} y={height - PAD.bottom + 15} textAnchor={p === 0 ? "start" : p === 100 ? "end" : "middle"}>
              {p === 0 ? "start of the ascent" : p === 100 ? "end" : "halfway in time"}
            </text>
          ))}
          {links.map(([r, s], i) => {
            const a = cmp.reference_velocity[r];
            const b = cmp.subject_velocity[s];
            return a == null || b == null ? null : <line key={i} className="viz-link" x1={x(cmp.grid[r]!)} y1={y(a)} x2={x(cmp.grid[s]!)} y2={y(b)} />;
          })}
          <path className="viz-sigma" d={sigma.length ? `${linePath([...sigma.map((p): [number, number] => [p.x, p.hi]), ...[...sigma].reverse().map((p): [number, number] => [p.x, p.lo])])}Z` : ""} />
          <path className="viz-line viz-line-ref" d={curve(cmp.reference_velocity)} />
          <path className="viz-line viz-line-sub" d={curve(cmp.subject_velocity)} />
          {splitX != null && (
            <g>
              <line className="viz-split" x1={x(splitX)} x2={x(splitX)} y1={PAD.top} y2={height - PAD.bottom} />
              <text className="viz-label" x={x(splitX) + (splitX > 60 ? -6 : 6)} y={PAD.top - 10} textAnchor={splitX > 60 ? "end" : "start"}>
                splits here, {Math.round(pct!)}% of the way up
              </text>
            </g>
          )}
          {hover != null && <line className="viz-cursor" x1={x(cmp.grid[hover]!)} x2={x(cmp.grid[hover]!)} y1={PAD.top} y2={height - PAD.bottom} />}
        </svg>
      )}
    </div>
  );
}
