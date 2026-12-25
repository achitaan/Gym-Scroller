import type { Measure, Rep, SetAnalysis } from "@/contracts";
import { indexAt, referenceInClip, sampleAt, topSpeed } from "@/viz/math";
import { OUTCOME_LABEL } from "@/viz/VelocityTrace";

/** One plate position. Metres, or pixels without a scale, from where the bar started the ascent; y is up. */
export interface Ring { x: number; y: number; speed: number | null }
export interface Column { rep: Rep; role: "reference" | "subject"; rings: Ring[]; name: string; speed: string }
export interface Card {
  lift: string;
  load: string | null;
  reps: Rep["outcome"][];
  headline: string;
  synthetic: boolean;
  columns: Column[];
  /** seconds between two rings */
  step: number;
  /** null without a scale: the plate then has no known size next to the path */
  plateRadius: number | null;
  /** height of a full rep, where the clip holds one to read it from */
  lockout: number | null;
  topSpeed: number | null;
  /** what the reader has to know before trusting the picture */
  notes: string[];
}
export interface Format { weight: (kg: number) => string; measure: (m: Measure) => { value: string; sigma: string | null; unit: string } | null }

const LIFT = { squat: "Squat", bench: "Bench press", deadlift: "Deadlift" } as const;
const STEPS = [0.05, 0.1, 0.2, 0.25, 0.5, 1];
const MAX_RINGS = 20; // more than this and even a fast rep looks crowded

export function subjectOf(a: SetAnalysis): Rep | null {
  return a.reps.find((r) => r.index === a.comparison?.subject_rep) ?? a.reps.find((r) => r.outcome === "failed") ?? a.reps.at(-1) ?? null;
}

/** Splits the server's summary so that the sentence that carries the finding can lead. */
export function finding(a: SetAnalysis): { headline: string; rest: string[] } {
  const [headline = a.failure.summary, ...rest] = a.failure.summary.match(/\S.*?[.!?](?=\s|$)/gs) ?? [];
  return { headline, rest };
}

export function ringStep(durations: number[]): number {
  const longest = Math.max(...durations);
  return STEPS.find((s) => longest / s <= MAX_RINGS) ?? STEPS.at(-1)!;
}

const ringCount = ({ concentric: c }: Rep, step: number) => Math.floor((c.end_s - c.start_s) / step + 1e-6) + 1;

export function rings(a: SetAnalysis, rep: Rep, step: number): Ring[] {
  const traj = a.trajectory;
  const xs = traj.x_m ?? traj.x_px;
  const ys = traj.y_m ?? traj.y_px;
  const { start_s } = rep.concentric;
  const [x0, y0] = [sampleAt(traj.t, xs, start_s), sampleAt(traj.t, ys, start_s)];
  if (x0 == null || y0 == null) return [];
  const out: Ring[] = [];
  for (let k = 0; k < ringCount(rep, step); k++) {
    const time = start_s + k * step;
    if (!traj.tracked[indexAt(traj.t, time)]) continue;
    out.push({ x: sampleAt(traj.t, xs, time)! - x0, y: sampleAt(traj.t, ys, time)! - y0, speed: traj.v_mps && sampleAt(traj.t, traj.v_mps, time) });
  }
  return out;
}

function speedText(m: Measure, f: Format): string {
  const shown = f.measure(m);
  return shown ? `mean ${shown.value}${shown.sigma ? ` \u00b1 ${shown.sigma}` : ""} ${shown.unit}` : "speed not measured";
}

/** Everything printed on the image. Null when the clip holds no rep to draw. */
export function buildCard(a: SetAnalysis, f: Format): Card | null {
  const subject = subjectOf(a);
  if (!subject) return null;
  const reference = referenceInClip(a);
  const shown = reference ? [reference, subject] : [subject];
  const step = ringStep(shown.map((r) => r.concentric.end_s - r.concentric.start_s));
  const columns = shown.map((rep): Column => ({
    rep, role: rep === reference ? "reference" : "subject", rings: rings(a, rep, step), name: `Rep ${rep.index}, ${OUTCOME_LABEL[rep.outcome]}`, speed: speedText(rep.mean_velocity, f),
  }));
  const full = shown.find((r) => r.outcome === "completed");
  const fullRings = columns.find((c) => c.rep === full)?.rings;
  const { headline, rest } = finding(a);
  const traj = a.trajectory;
  const has = (code: string) => a.issues.some((i) => i.code === code);
  return {
    lift: LIFT[a.lift],
    load: a.load_kg == null ? null : f.weight(a.load_kg),
    reps: a.reps.map((r) => r.outcome),
    // "No rep failed" says little about a set of several; the next sentence says which rep was closest.
    headline: (a.reps.length > 1 && subject.outcome === "completed" && rest[0]) || headline,
    synthetic: a.is_demo === true,
    columns,
    step,
    plateRadius: traj.y_m ? (a.calibration.plate_diameter_m ?? 0.45) / 2 : null,
    lockout: fullRings?.length ? Math.max(...fullRings.map((r) => r.y)) : null,
    topSpeed: topSpeed(traj, a.reps),
    notes: [
      columns.some((c) => c.rings.length < ringCount(c.rep, step)) && "Gaps: plate not seen.",
      has("noisy_track") && "Jittery track, so speeds are rough.",
      has("rep_hidden") && "A rep may be missing.",
    ].filter((n) => n !== false),
  };
}

export interface Box { x: number; y: number; w: number; h: number }

/** One scale for both columns and both axes, so that heights and spacings can be compared by eye. */
export function fitStrobe(columns: Column[], radius: number, { lo, hi }: { lo: number; hi: number }, box: Box): { scale: number; ring: number; place: (column: number, r: Ring) => [number, number] } {
  const sides = columns.map((c) => c.rings.map((r) => r.x)).map((xs) => (xs.length ? [Math.min(...xs), Math.max(...xs)] as const : [0, 0] as const));
  const wide = Math.max(...sides.map(([a, b]) => b - a));
  const slot = box.w / columns.length;
  const scale = Math.min(box.h / (hi - lo + 2 * radius || 1), (slot * 0.96) / (wide + 2 * radius || 1));
  return {
    scale,
    ring: radius * scale,
    place: (i, r) => [box.x + slot * (i + 0.5) + (r.x - (sides[i]![0] + sides[i]![1]) / 2) * scale, box.y + box.h - (r.y - lo + radius) * scale],
  };
}
