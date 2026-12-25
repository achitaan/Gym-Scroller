import type { LiftProgress } from "@/contracts";
import { parseDay, shortDate } from "../dates";
import { useUnits } from "../units";
import { scale, ticks, useProbe, useWidth } from "./frame";

type Fit = [string, number, number, number];
export interface Miss { day: string; weightKg: number }

const time = (day: string) => parseDay(day).getTime();
const line = (pts: [number, number][]) => pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");

/** Estimated 1RM per session, its smoothed level with an 80% band, and logged misses at the weight that was missed. */
export function ProgressChart({ progress, misses }: { progress: LiftProgress; misses: Miss[] }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const { toDisplay, weightUnit, weight } = useUnits();
  const fitted = progress.fitted as unknown as Fit[];
  const points = progress.points;
  const height = width > 700 ? 340 : 260;
  const pad = { l: 40, r: 12, t: 16, b: 28 };

  const days = [...points.map((p) => time(p.day)), ...misses.map((m) => time(m.day)), ...fitted.map((f) => time(f[0]))];
  const vals = [
    ...points.flatMap((p) => (p.e1rm.value == null ? [] : [p.e1rm.value])), ...misses.map((m) => m.weightKg), ...fitted.flatMap((f) => [f[2], f[3]]),
  ].map(toDisplay);
  const d0 = Math.min(...days), d1 = Math.max(...days);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const margin = Math.max(2, (hi - lo) * 0.08);
  const x = scale(d0, d1, pad.l + 6, width - pad.r - 6);
  const y = scale(lo - margin, hi + margin, height - pad.b, pad.t);

  const shown = points.filter((p) => p.e1rm.value != null);
  const probe = useProbe(shown.map((p) => x(time(p.day))));
  const sel = probe.at == null ? null : shown[probe.at]!;
  const first = shown[0], latest = shown.at(-1);
  const turns = (progress.change_points ?? []).map((day, i) => `around ${shortDate(day)}, ${progress.change_words?.[i] ?? "direction not worked out"}`);
  const summary = [
    `Estimated one-rep max in ${weightUnit}.`,
    first && latest && first !== latest ? `From ${weight(first.e1rm.value)} on ${shortDate(first.day)} to ${weight(latest.e1rm.value)} on ${shortDate(latest.day)}.` : "",
    `${progress.verdict_reason.replace(/\.$/, "")}.`,
    turns.length ? `The trend turned ${turns.join("; ")}.` : "",
    misses.length ? `${misses.length} failed ${misses.length === 1 ? "set" : "sets"}, the last at ${weight(misses[0]!.weightKg)}.` : "",
    "Arrow keys step through the sessions. The table below lists them.",
  ].filter(Boolean).join(" ");
  const steps = width > 700 ? 5 : 2;
  const xTicks = Array.from({ length: d1 > d0 ? steps + 1 : 1 }, (_, i) => d0 + ((d1 - d0) * i) / steps);

  return (
    <figure className="chart" ref={ref}>
      <figcaption className="legend">
        <span><svg width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="3.5" fill="none" stroke="var(--ink-3)" strokeWidth="1.500" /></svg>Best set of a session</span>
        <span><svg width="22" height="14" aria-hidden="true"><rect y="2" width="22" height="10" fill="var(--band)" /><path d="M0 7h22" stroke="var(--ink)" strokeWidth="2" /></svg>Smoothed level, 80% band</span>
        {misses.length > 0 && <span><MissMark cx={7} cy={7} standalone />Failed set, at the weight on the bar</span>}
        {turns.length > 0 && <span><svg width="10" height="14" aria-hidden="true"><path d="M5 0v14" stroke="var(--ink-3)" strokeDasharray="3 3" /></svg>Trend turned {turns.join("; ")}</span>}
      </figcaption>
      <div className="plot">
        <svg width={width} height={height} role="img" aria-label={summary} {...probe.props}>
          {ticks(lo - margin, hi + margin, 4).map((v) => (
            <g key={v}>
              <line x1={pad.l} x2={width - pad.r} y1={y(v)} y2={y(v)} stroke="var(--rule)" />
              <text x={pad.l - 8} y={y(v)} dy="0.35em" textAnchor="end" className="tick">{v}</text>
            </g>
          ))}
          {xTicks.map((t, i) => (
            <text key={t} x={x(t)} y={height - 8} textAnchor={i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"} className="tick">
              {new Date(t).toLocaleDateString("en", { month: "short", day: "numeric" })}
            </text>
          ))}
          {progress.change_points?.map((c) => (
            <line key={c} x1={x(time(c))} x2={x(time(c))} y1={pad.t} y2={height - pad.b} stroke="var(--ink-3)" strokeDasharray="3 3" />
          ))}
          {fitted.length > 1 && (
            <>
              <path d={`${line(fitted.map((f) => [x(time(f[0])), y(toDisplay(f[3]))]))}${line([...fitted].reverse().map((f) => [x(time(f[0])), y(toDisplay(f[2]))])).replace("M", "L")}Z`} fill="var(--band)" />
              <path d={line(fitted.map((f) => [x(time(f[0])), y(toDisplay(f[1]))]))} fill="none" stroke="var(--ink)" strokeWidth="2" strokeLinejoin="round" />
            </>
          )}
          {shown.map((p, i) => (
            <circle key={`${p.workout_id}-${i}`} cx={x(time(p.day))} cy={y(toDisplay(p.e1rm.value!))} r={probe.at === i ? 6 : 4} fill={probe.at === i ? "var(--ink)" : "var(--bg)"} stroke={probe.at === i ? "var(--ink)" : "var(--ink-3)"} strokeWidth="1.500" />
          ))}
          {misses.map((m, i) => <MissMark key={i} cx={x(time(m.day))} cy={y(toDisplay(m.weightKg))} />)}
          {sel && <line x1={x(time(sel.day))} x2={x(time(sel.day))} y1={pad.t} y2={height - pad.b} stroke="var(--ink)" strokeWidth="1" opacity="0.5" />}
        </svg>
        {sel && (
          <div className="tip" role="status" style={{ left: Math.min(width - 190, Math.max(0, x(time(sel.day)) - 95)), top: 0 }}>
            <strong className="num">{weight(sel.e1rm.value)}</strong>
            <span>{sel.e1rm.sigma != null && `±${toDisplay(sel.e1rm.sigma).toFixed(1)}, estimated`}</span>
            <span>{shortDate(sel.day)}: {weight(sel.weight_kg)} × {sel.reps}{sel.rpe != null && ` @ ${sel.rpe}`}</span>
          </div>
        )}
      </div>
    </figure>
  );
}

function MissMark({ cx, cy, standalone }: { cx: number; cy: number; standalone?: boolean }) {
  const mark = <path d={`M${cx - 4.5} ${cy - 4.5}l9 9m0 -9l-9 9`} stroke="var(--miss)" strokeWidth="2.500" />;
  return standalone ? <svg width="14" height="14" aria-hidden="true">{mark}</svg> : mark;
}

const SPARK = 52;

export function Sparkline({ progress }: { progress: LiftProgress }) {
  const [ref, width] = useWidth<HTMLDivElement>(120, 40);
  const fitted = progress.fitted as unknown as Fit[];
  if (fitted.length < 2) return <div ref={ref} className="spark" />;
  const x = scale(time(fitted[0]![0]), time(fitted.at(-1)![0]), 2, width - 6);
  const y = scale(Math.min(...fitted.map((f) => f[2])), Math.max(...fitted.map((f) => f[3])), SPARK - 3, 3);
  return (
    <div ref={ref} className="spark">
      <svg width={width} height={SPARK} aria-hidden="true">
        <path d={`${line(fitted.map((f) => [x(time(f[0])), y(f[3])]))}${line([...fitted].reverse().map((f) => [x(time(f[0])), y(f[2])])).replace("M", "L")}Z`} fill="var(--band)" />
        <SparkLine points={fitted.map((f) => [x(time(f[0])), y(f[1])])} />
      </svg>
    </div>
  );
}

/** The same for plain logged numbers: they are joined as they are, without a band, because nothing is estimated. */
export function LoggedSparkline({ points, label }: { points: { day: string; value: number }[]; label: string }) {
  const [ref, width] = useWidth<HTMLDivElement>(120, 40);
  const values = points.map((p) => p.value);
  const lo = Math.min(...values), hi = Math.max(...values);
  const half = Math.max(hi - lo, hi * 0.1) / 2;             // a change of one small plate must not climb the whole height
  const x = scale(time(points[0]!.day), time(points.at(-1)!.day), 2, width - 6);
  const y = scale((lo + hi) / 2 - half, (lo + hi) / 2 + half, SPARK - 6, 6);
  return (
    <div ref={ref} className="spark">
      <svg width={width} height={SPARK} role="img" aria-label={label}><SparkLine points={points.map((p) => [x(time(p.day)), y(p.value)])} /></svg>
    </div>
  );
}

function SparkLine({ points }: { points: [number, number][] }) {
  const [cx, cy] = points.at(-1)!;
  return (
    <>
      <path d={line(points)} fill="none" stroke="var(--ink)" strokeWidth="2" strokeLinejoin="round" />
      <circle cx={cx} cy={cy} r="4" fill="var(--ink)" stroke="var(--bg)" strokeWidth="2" />
    </>
  );
}
