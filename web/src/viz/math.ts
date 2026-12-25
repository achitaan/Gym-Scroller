import type { Rep, SetAnalysis, SkeletonFrame, Trajectory } from "@/contracts";

export type Vec3 = [number, number, number];
export type Run = { from: number; to: number };

/** Index of the sample nearest to `time` in an ascending clock. */
export function indexAt(t: readonly number[], time: number): number {
  if (t.length === 0) return -1;
  let lo = 0;
  let hi = t.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (t[mid]! <= time) lo = mid;
    else hi = mid;
  }
  return time - t[lo]! <= t[hi]! - time ? lo : hi;
}

/** Linear interpolation, clamped to the ends. Null when there is nothing to read. */
export function sampleAt(t: readonly number[], v: readonly number[], time: number): number | null {
  if (t.length === 0) return null;
  if (time <= t[0]!) return v[0] ?? null;
  const last = t.length - 1;
  if (time >= t[last]!) return v[last] ?? null;
  let i = indexAt(t, time);
  if (t[i]! > time) i -= 1;
  const span = t[i + 1]! - t[i]!;
  const a = v[i];
  const b = v[i + 1];
  if (a == null || b == null) return null;
  return span > 0 ? a + ((b - a) * (time - t[i]!)) / span : a;
}

/** Inclusive index runs where `flag` equals `value`. */
export function runs(flag: readonly boolean[], value = true): Run[] {
  const out: Run[] = [];
  let start = -1;
  for (let i = 0; i <= flag.length; i++) {
    const on = i < flag.length && flag[i] === value;
    if (on && start < 0) start = i;
    if (!on && start >= 0) {
      out.push({ from: start, to: i - 1 });
      start = -1;
    }
  }
  return out;
}

export function linePath(points: Iterable<readonly [number, number]>): string {
  let d = "";
  for (const [x, y] of points) d += `${d ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
  return d;
}

/** Round tick values covering [lo, hi]. */
export function ticks(lo: number, hi: number, count: number): number[] {
  const raw = (hi - lo) / Math.max(1, count);
  if (!(raw > 0) || !Number.isFinite(raw)) return [lo];
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 2.5, 5, 10].find((m) => m * mag >= raw) ?? 10) * mag;
  const out: number[] = [];
  for (let k = Math.ceil(lo / step - 1e-9); k * step <= hi + step * 1e-9; k++) out.push(Number((k * step).toFixed(6)));
  return out;
}

/** Decimals needed to print these ticks without rounding two of them together. */
export function tickDigits(values: readonly number[]): number {
  return [0, 1, 2].find((d) => values.every((v) => Math.abs(v - Number(v.toFixed(d))) < 1e-9)) ?? 3;
}

/** Whole rep in time. A deadlift goes up first, so the lowering can sit on either side of the ascent. */
export function repSpan(rep: Rep): { start: number; end: number } {
  const { concentric: up, eccentric: down } = rep;
  return down ? { start: Math.min(up.start_s, down.start_s), end: Math.max(up.end_s, down.end_s) } : { start: up.start_s, end: up.end_s };
}

export function repAt(reps: readonly Rep[], time: number): Rep | null {
  return reps.find((r) => time >= repSpan(r).start && time <= repSpan(r).end) ?? null;
}

/** Concentric sample range of a rep, inclusive. */
export function concentricRun(traj: Trajectory, rep: Rep): Run {
  return { from: indexAt(traj.t, rep.concentric.start_s), to: indexAt(traj.t, rep.concentric.end_s) };
}

/**
 * Moment the bar passes the sticking height on the way up. The contract gives height as a
 * percentage of concentric range, so the time is read back off the measured path.
 * A failed rep has no "way up" past it: there the sticking point is where the bar stopped.
 */
export function stickingTime(traj: Trajectory, rep: Rep): number | null {
  const pct = rep.sticking_height.value;
  if (rep.outcome === "failed") return rep.concentric.end_s;
  if (pct == null) return null;
  const y = traj.y_m ?? traj.y_px;
  const { from, to } = concentricRun(traj, rep);
  if (from < 0 || to <= from) return null;
  let top = from;
  for (let i = from; i <= to; i++) if (y[i]! > y[top]!) top = i;
  const target = y[from]! + ((y[top]! - y[from]!) * pct) / 100;
  // Several samples can share a height when the bar nearly stops; take the slowest.
  const tol = Math.abs(y[top]! - y[from]!) * 0.04;
  let best = -1;
  for (let i = from; i <= top; i++) {
    if (Math.abs(y[i]! - target) > tol) continue;
    if (best < 0 || (traj.v_mps && Math.abs(traj.v_mps[i]!) < Math.abs(traj.v_mps[best]!))) best = i;
  }
  return best < 0 ? null : traj.t[best]!;
}

/** Speed that maps to the "fast" end of the ramp: the quickest upward speed of the set. */
export function topSpeed(traj: Trajectory, reps: readonly Rep[]): number | null {
  if (!traj.v_mps || reps.length === 0) return null;
  let max = 0;
  for (const rep of reps) {
    const { from, to } = concentricRun(traj, rep);
    for (let i = Math.max(0, from); i <= to; i++) max = Math.max(max, traj.v_mps[i] ?? 0);
  }
  return max > 0 ? max : null;
}

export type Rgb = [number, number, number];

export function parseColor(css: string): Rgb {
  const s = css.trim();
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(s)?.[1];
  if (hex) {
    const full = hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex;
    return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16)) as Rgb;
  }
  const nums = s.match(/[\d.]+/g)?.slice(0, 3).map(Number);
  return nums?.length === 3 ? (nums as Rgb) : [128, 128, 128];
}

/** 0 = stalled, 1 = as fast as the set got. */
export function speedMix(v: number, top: number, slow: Rgb, fast: Rgb): Rgb {
  const k = Math.min(1, Math.max(0, v / top));
  return [0, 1, 2].map((i) => Math.round(slow[i]! + (fast[i]! - slow[i]!) * k)) as Rgb;
}

export const rgb = (c: Rgb): string => `rgb(${c[0]} ${c[1]} ${c[2]})`;

/** Where the reference rep was at the same time into its own ascent; null outside the subject's ascent. */
export function ghostTime(time: number, subject: Rep, reference: Rep): number | null {
  const { start_s, end_s } = subject.concentric;
  if (time < start_s || time > end_s) return null;
  return Math.min(reference.concentric.end_s, reference.concentric.start_s + (time - start_s));
}

export function jointsOf(frame: SkeletonFrame): (Vec3 | null)[] {
  return frame.joints as (Vec3 | null)[];
}

/** Standard loading order, heaviest inside, for one side of a 20 kg bar. */
export const PLATES_KG = [25, 20, 15, 10, 5, 2.5, 1.25] as const;

export function platesPerSide(loadKg: number, barKg = 20): number[] {
  let side = (loadKg - barKg) / 2;
  const out: number[] = [];
  for (const p of PLATES_KG) {
    while (side >= p - 1e-6) {
      out.push(p);
      side -= p;
    }
  }
  return out;
}

/**
 * Share of the ascent's duration (0..100) at which the bar first reaches `pct` of a full rep.
 * A failed rep covers only part of the range; its sticking height says how much.
 */
export function timeShareAtHeight(traj: Trajectory, rep: Rep, pct: number): number | null {
  const y = traj.y_m ?? traj.y_px;
  const { from, to } = concentricRun(traj, rep);
  if (from < 0 || to <= from) return null;
  let top = -Infinity;
  for (let i = from; i <= to; i++) top = Math.max(top, y[i]!);
  const covered = rep.outcome === "failed" ? rep.sticking_height.value : 100;
  if (!covered) return null;
  const target = y[from]! + ((top - y[from]!) * pct) / covered;
  for (let i = from; i <= to; i++) if (y[i]! >= target - 1e-9) return ((i - from) / (to - from)) * 100;
  return null;
}

/**
 * The compared rep when it belongs to this clip. The server falls back to an earlier clip only when
 * this one holds no other completed rep, and then the index points into that clip instead.
 */
export function referenceInClip(a: SetAnalysis): Rep | null {
  const cmp = a.comparison;
  if (!cmp) return null;
  return a.reps.find((r) => r.index === cmp.reference_rep && r.index !== cmp.subject_rep && r.outcome === "completed" && r.concentric_duration.value != null) ?? null;
}
