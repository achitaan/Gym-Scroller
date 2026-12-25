import { useEffect, useMemo, useRef } from "react";
import type { Rep, SetAnalysis } from "@/contracts";
import { concentricRun, indexAt, linePath, repSpan, sampleAt, stickingTime, ticks, topSpeed } from "./math";
import type { Playhead } from "./playhead";
import { useWidth } from "./useSize";
import "./viz.css";

interface Props {
  analysis: SetAnalysis;
  head: Playhead;
  /** Rep drawn in full. */
  rep: Rep;
  height?: number;
}

const PAD = { left: 40, right: 16, top: 14, bottom: 30 };

export const speedColor = (v: number, top: number): string =>
  `color-mix(in oklab, var(--viz-fast) ${Math.round(Math.min(1, Math.max(0, v / top)) * 100)}%, var(--viz-slow))`;

/** Side view of where the bar travelled. Both axes share one scale, so drift is not exaggerated. */
export function BarPath({ analysis, head, rep, height = 360 }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const dot = useRef<SVGCircleElement>(null);
  const traj = analysis.trajectory;
  const metric = traj.x_m != null && traj.y_m != null;
  const xs = traj.x_m ?? traj.x_px;
  const ys = traj.y_m ?? traj.y_px;
  const top = useMemo(() => topSpeed(traj, analysis.reps), [traj, analysis.reps]);

  const box = useMemo(() => {
    let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
    for (const r of analysis.reps) {
      const from = indexAt(traj.t, repSpan(r).start);
      const to = indexAt(traj.t, repSpan(r).end);
      for (let i = from; i <= to; i++) {
        if (!traj.tracked[i]) continue;
        x0 = Math.min(x0, xs[i]!);
        x1 = Math.max(x1, xs[i]!);
        y0 = Math.min(y0, ys[i]!);
        y1 = Math.max(y1, ys[i]!);
      }
    }
    return { x0, x1, y0, y1 };
  }, [analysis.reps, traj, xs, ys]);

  const plotH = height - PAD.top - PAD.bottom;
  const plotW = Math.max(1, width - PAD.left - PAD.right);
  const scale = Math.min(plotH / (box.y1 - box.y0 || 1), plotW / (box.x1 - box.x0 || 1));
  const { from, to } = concentricRun(traj, rep);
  const origin = xs[from] ?? 0;
  const cx = PAD.left + plotW / 2 - ((box.x0 + box.x1) / 2 - origin) * scale;
  const px = (v: number) => cx + (v - origin) * scale;
  const py = (v: number) => PAD.top + plotH - (v - box.y0) * scale;

  useEffect(() => {
    const draw = (time: number) => {
      const x = sampleAt(traj.t, xs, time);
      const y = sampleAt(traj.t, ys, time);
      const el = dot.current;
      if (!el || x == null || y == null) return;
      el.setAttribute("visibility", traj.tracked[indexAt(traj.t, time)] ? "visible" : "hidden");
      el.setAttribute("cx", px(x).toFixed(1));
      el.setAttribute("cy", py(y).toFixed(1));
    };
    draw(head.time);
    return head.subscribe(draw);
  });

  const trace = (a: number, b: number) => {
    const pts: [number, number][] = [];
    for (let i = a; i <= b; i++) if (traj.tracked[i]) pts.push([px(xs[i]!), py(ys[i]!)]);
    return linePath(pts);
  };
  const stick = stickingTime(traj, rep);
  const drift = rep.path_deviation.value;
  const label = `Side view of the bar path, rep ${rep.index}.${drift != null ? ` Largest drift ${(drift * 100).toFixed(1)} centimetres.` : ""}`;

  return (
    <div className="viz viz-path" ref={ref}>
      <div className="viz-caption">
        <span>Bar path, rep {rep.index}</span>
        <span className="viz-note">{metric ? "cm, true proportions" : "no scale, shape only"}</span>
      </div>
      {width > 0 && Number.isFinite(box.x0) && (
        <svg width={width} height={height} role="img" aria-label={label}>
          {metric &&
            ticks(box.y0, box.y1, 5).map((v) => (
              <g key={v}>
                <line className="viz-grid" x1={PAD.left} x2={width - PAD.right} y1={py(v)} y2={py(v)} />
                <text className="viz-tick" x={PAD.left - 6} y={py(v)} dy="0.32em" textAnchor="end">{Math.round(v * 100)}</text>
              </g>
            ))}
          <line className="viz-plumb" x1={px(origin)} x2={px(origin)} y1={PAD.top} y2={height - PAD.bottom} />
          <text className="viz-tick" x={px(origin)} y={height - PAD.bottom + 16} textAnchor="middle">straight up from the start</text>
          {analysis.reps.filter((r) => r.index !== rep.index).map((r) => {
            const run = concentricRun(traj, r);
            return <path key={r.index} className="viz-line viz-line-other" d={trace(run.from, run.to)} />;
          })}
          {rep.eccentric && <path className="viz-line viz-line-down" d={trace(indexAt(traj.t, rep.eccentric.start_s), indexAt(traj.t, rep.eccentric.end_s))} />}
          {top == null ? (
            <path className="viz-line viz-line-strong" d={trace(from, to)} />
          ) : (
            Array.from({ length: Math.max(0, to - from) }, (_, k) => from + k).map((i) =>
              traj.tracked[i] && traj.tracked[i + 1] ? (
                <line key={i} className="viz-line viz-line-strong" x1={px(xs[i]!)} y1={py(ys[i]!)} x2={px(xs[i + 1]!)} y2={py(ys[i + 1]!)} style={{ stroke: speedColor(traj.v_mps![i]!, top) }} />
              ) : null,
            )
          )}
          {stick != null && (
            <g transform={`translate(${px(sampleAt(traj.t, xs, stick)!)} ${py(sampleAt(traj.t, ys, stick)!)})`}>
              <path className="viz-stick" d="M8 0L17 -5.5V5.5Z" />
              <text className="viz-label" x={21} dy="0.32em">sticks here</text>
            </g>
          )}
          <circle ref={dot} className="viz-dot" r={6} />
        </svg>
      )}
    </div>
  );
}

/** Key shared by every speed-coloured mark on the page. */
export function SpeedKey({ top }: { top: number | null }) {
  if (top == null) return null;
  return (
    <div className="viz viz-key" role="img" aria-label={`Line colour shows upward speed from 0 to ${top.toFixed(2)} metres per second`}>
      <span>stalled</span>
      <i />
      <span>{top.toFixed(2)} m/s</span>
    </div>
  );
}
