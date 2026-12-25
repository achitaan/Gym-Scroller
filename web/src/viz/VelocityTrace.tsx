import { memo, useEffect, useId, useMemo, useRef, type KeyboardEvent, type PointerEvent } from "react";
import type { Rep, SetAnalysis } from "@/contracts";
import { indexAt, linePath, runs, sampleAt, stickingTime, tickDigits, ticks, topSpeed } from "./math";
import type { Playhead } from "./playhead";
import { useWidth } from "./useSize";
import "./viz.css";

const PAD = { left: 36, right: 12, top: 30, bottom: 22 };

export interface TraceDomain { start: number; end: number }

interface Props {
  analysis: SetAnalysis;
  head: Playhead;
  /** Visible time window. Defaults to the whole clip. */
  domain?: TraceDomain;
  height?: number;
  onScrubStart?: () => void;
}

interface Series {
  values: number[];
  sigma: number[] | null;
  unit: string;
  label: string;
  /** upward speed mapped to the fast end of the ramp; null when the series is not a speed */
  top: number | null;
}

function seriesOf(a: SetAnalysis): Series {
  const { v_mps, v_sigma_mps, y_px } = a.trajectory;
  if (v_mps) return { values: v_mps, sigma: v_sigma_mps, unit: "m/s", label: "Bar speed", top: topSpeed(a.trajectory, a.reps) };
  // Without a scale there is no speed in m/s. Height as a share of its own range is still true.
  const lo = Math.min(...y_px);
  const span = Math.max(...y_px) - lo || 1;
  return { values: y_px.map((y) => ((y - lo) / span) * 100), sigma: null, unit: "%", label: "Bar height, share of range", top: null };
}

export const signed = (v: number, digits = 2): string => `${v < 0 ? "\u2212" : ""}${Math.abs(v).toFixed(digits)}`;

export function VelocityTrace({ analysis, head, domain, height = 210, onScrubStart }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const series = useMemo(() => seriesOf(analysis), [analysis]);
  const start = domain?.start ?? head.start;
  const end = domain?.end ?? head.end;
  const plotW = Math.max(1, width - PAD.left - PAD.right);
  const x = (t: number) => PAD.left + ((t - start) / (end - start || 1)) * plotW;

  const [lo, hi] = useMemo(() => {
    if (series.unit === "%") return [0, 100];
    let min = 0;
    let max = 0;
    series.values.forEach((v, i) => {
      const t = analysis.trajectory.t[i]!;
      if (t < start || t > end || !analysis.trajectory.tracked[i]) return;
      const s = series.sigma?.[i] ?? 0;
      min = Math.min(min, v - s);
      max = Math.max(max, v + s);
    });
    return max > min ? [min - (max - min) * 0.04, max + (max - min) * 0.06] : [0, 1];
  }, [series, analysis, start, end]);
  const plotH = height - PAD.top - PAD.bottom;
  const y = (v: number) => PAD.top + ((hi - v) / (hi - lo)) * plotH;

  const line = useRef<SVGLineElement>(null);
  const dot = useRef<SVGCircleElement>(null);
  const readout = useRef<HTMLOutputElement>(null);
  const slider = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const draw = (time: number) => {
      const i = indexAt(analysis.trajectory.t, time);
      const seen = analysis.trajectory.tracked[i] ?? false;
      const v = seen ? sampleAt(analysis.trajectory.t, series.values, time) : null;
      const px = x(time);
      const visible = time >= start - 1e-6 && time <= end + 1e-6;
      line.current?.setAttribute("transform", `translate(${px.toFixed(1)} 0)`);
      line.current?.setAttribute("visibility", visible ? "visible" : "hidden");
      dot.current?.setAttribute("visibility", visible && v != null ? "visible" : "hidden");
      if (v != null) {
        dot.current?.setAttribute("cx", px.toFixed(1));
        dot.current?.setAttribute("cy", y(v).toFixed(1));
      }
      const s = series.sigma?.[i];
      const digits = series.unit === "%" ? 0 : 2;
      const text = v == null ? "Bar not seen here" : `${signed(v, digits)}${s != null ? ` \u00b1 ${s.toFixed(digits)}` : ""} ${series.unit}`;
      if (readout.current) readout.current.textContent = text;
      slider.current?.setAttribute("aria-valuenow", time.toFixed(2));
      slider.current?.setAttribute("aria-valuetext", `${time.toFixed(2)} seconds, ${text}`);
    };
    draw(head.time);
    return head.subscribe(draw);
  });

  const scrub = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    head.set(Math.min(end, Math.max(start, start + ((e.clientX - box.left - PAD.left) / plotW) * (end - start))));
  };
  const onKey = (e: KeyboardEvent) => {
    const frame = 1 / (analysis.video.analysed_fps || 30);
    const step = { ArrowLeft: -frame, ArrowRight: frame, PageUp: 1, PageDown: -1 }[e.key];
    const jump = { Home: start, End: end }[e.key];
    if (step == null && jump == null) return;
    e.preventDefault();
    onScrubStart?.();
    head.set(jump ?? head.time + step! * (e.shiftKey ? 5 : 1));
  };

  return (
    <div className="viz viz-trace" ref={ref}>
      <div className="viz-caption">
        <span>{series.label}{series.unit === "m/s" && ", up is positive"}</span>
        <output ref={readout} className="viz-readout" aria-live="off" />
      </div>
      {width > 0 && (
        <svg
          ref={slider}
          width={width}
          height={height}
          className="viz-scrub"
          role="slider"
          tabIndex={0}
          aria-label={`${series.label} over time. Drag or use the arrow keys to move through the clip.`}
          aria-valuemin={Number(start.toFixed(2))}
          aria-valuemax={Number(end.toFixed(2))}
          aria-valuenow={Number(head.time.toFixed(2))}
          onKeyDown={onKey}
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            onScrubStart?.();
            scrub(e);
          }}
          onPointerMove={(e) => e.currentTarget.hasPointerCapture(e.pointerId) && scrub(e)}
        >
          <StaticLayer analysis={analysis} series={series} start={start} end={end} lo={lo} hi={hi} width={width} height={height} />
          <line ref={line} className="viz-cursor" x1={0} x2={0} y1={PAD.top - 6} y2={height - PAD.bottom} />
          <circle ref={dot} className="viz-dot" r={5} />
        </svg>
      )}
    </div>
  );
}

interface LayerProps { analysis: SetAnalysis; series: Series; start: number; end: number; lo: number; hi: number; width: number; height: number }

const StaticLayer = memo(function StaticLayer({ analysis, series, start, end, lo, hi, width, height }: LayerProps) {
  const id = useId();
  const { t, tracked } = analysis.trajectory;
  const plotW = Math.max(1, width - PAD.left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (time: number) => PAD.left + ((time - start) / (end - start || 1)) * plotW;
  const y = (v: number) => PAD.top + ((hi - v) / (hi - lo)) * plotH;
  const bottom = height - PAD.bottom;
  const seen = runs(tracked);
  const gaps = runs(tracked, false);
  const band = (r: { from: number; to: number }) => {
    const s = series.sigma;
    if (!s) return "";
    const upper: [number, number][] = [];
    const lower: [number, number][] = [];
    for (let i = r.from; i <= r.to; i++) {
      upper.push([x(t[i]!), y(series.values[i]! + s[i]!)]);
      lower.push([x(t[i]!), y(series.values[i]! - s[i]!)]);
    }
    return `${linePath([...upper, ...lower.reverse()])}Z`;
  };
  const curve = (r: { from: number; to: number }) =>
    linePath(Array.from({ length: r.to - r.from + 1 }, (_, k): [number, number] => [x(t[r.from + k]!), y(series.values[r.from + k]!)]));
  const levels = ticks(lo, hi, 4);
  const digits = tickDigits(levels);
  const starts = analysis.reps.map((r) => x(r.concentric.start_s));
  const tight = starts.some((at, i) => i > 0 && at - starts[i - 1]! < 34);

  return (
    <g>
      <defs>
        <clipPath id={`${id}c`}><rect x={PAD.left} y={PAD.top - 4} width={plotW} height={plotH + 8} /></clipPath>
        {series.top && (
          <linearGradient id={`${id}s`} gradientUnits="userSpaceOnUse" x1={0} x2={0} y1={y(0)} y2={y(series.top)}>
            <stop offset="0" className="viz-stop-slow" />
            <stop offset="1" className="viz-stop-fast" />
          </linearGradient>
        )}
      </defs>
      {levels.map((v) => (
        <g key={v}>
          <line className={v === 0 ? "viz-zero" : "viz-grid"} x1={PAD.left} x2={width - PAD.right} y1={y(v)} y2={y(v)} />
          <text className="viz-tick" x={PAD.left - 6} y={y(v)} dy="0.32em" textAnchor="end">{signed(v, digits)}</text>
        </g>
      ))}
      {ticks(start, end, Math.max(2, Math.floor(plotW / 90))).map((s) => (
        <text key={s} className="viz-tick" x={x(s)} y={bottom + 15} textAnchor="middle">{Number(s.toFixed(2))} s</text>
      ))}
      <g clipPath={`url(#${id}c)`}>
        {analysis.reps.map((r) => (
          <rect key={r.index} className="viz-repband" x={x(r.concentric.start_s)} width={Math.max(1, x(r.concentric.end_s) - x(r.concentric.start_s))} y={PAD.top} height={plotH} />
        ))}
        {gaps.map((g) => (
          <rect key={g.from} className="viz-gap" x={x(t[g.from]!)} width={Math.max(2, x(t[g.to]!) - x(t[g.from]!))} y={bottom - 6} height={6} />
        ))}
        {seen.map((r) => <path key={r.from} className="viz-sigma" d={band(r)} />)}
        {seen.map((r) => <path key={r.from} className="viz-line viz-line-quiet" d={curve(r)} />)}
        {series.top &&
          analysis.reps.map((rep) =>
            seen.map((r) => {
              const from = Math.max(r.from, indexAt(t, rep.concentric.start_s));
              const to = Math.min(r.to, indexAt(t, rep.concentric.end_s));
              return to > from ? <path key={`${rep.index}-${r.from}`} className="viz-line" style={{ stroke: `url(#${id}s)` }} d={curve({ from, to })} /> : null;
            }),
          )}
      </g>
      {analysis.reps.map((r) => <RepTag key={r.index} rep={r} tight={tight} x0={x(r.concentric.start_s)} x1={x(r.concentric.end_s)} min={PAD.left} max={width - PAD.right} />)}
      {analysis.reps.map((rep) => {
        const at = stickingTime(analysis.trajectory, rep);
        if (at == null || at < start || at > end) return null;
        const v = sampleAt(t, series.values, at);
        if (v == null) return null;
        return (
          <path key={rep.index} className="viz-stick" d="M0 7 L5.5 16 L-5.5 16 Z" transform={`translate(${x(at)} ${Math.min(y(v), bottom - 16)})`}>
            <title>{`Rep ${rep.index} sticking point`}</title>
          </path>
        );
      })}
    </g>
  );
});

/** In a tight row, a made rep keeps its number and any other keeps its light. */
function RepTag({ rep, tight, x0, x1, min, max }: { rep: Rep; tight: boolean; x0: number; x1: number; min: number; max: number }) {
  if (x1 < min || x0 > max) return null;
  const mid = Math.min(max - 12, Math.max(min + 12, (Math.max(x0, min) + Math.min(x1, max)) / 2));
  return (
    <g transform={`translate(${mid} 16)`}>
      <title>{`Rep ${rep.index}, ${OUTCOME_LABEL[rep.outcome]}`}</title>
      {(!tight || rep.outcome === "completed") && <text className="viz-reptag" x={tight ? 0 : -4} dy="0.35em" textAnchor={tight ? "middle" : "end"}>{rep.index}</text>}
      {(!tight || rep.outcome !== "completed") && <OutcomeMark outcome={rep.outcome} x={tight ? 0 : 6} />}
    </g>
  );
}

export const OUTCOME_LABEL = { completed: "made", failed: "missed", uncertain: "unclear" } as const;

/** Referee light: a filled white disc for made, a red disc with a cross for missed, a ring when unclear. */
export function OutcomeMark({ outcome, x = 0, r = 5.5 }: { outcome: Rep["outcome"]; x?: number; r?: number }) {
  const k = r * 0.45;
  return (
    <g transform={`translate(${x} 0)`} className={`viz-light viz-light-${outcome}`}>
      <circle r={r} />
      {outcome === "failed" && <path d={`M${-k} ${-k}L${k} ${k}M${k} ${-k}L${-k} ${k}`} />}
      {outcome === "uncertain" && <path d={`M${-k} 0H${k}`} />}
    </g>
  );
}
