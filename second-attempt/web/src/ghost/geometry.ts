import type { GhostFrame, GhostRep, GhostTrack, RecordingAnalysis, TimeMap } from "./contracts.gen";

/** Pure geometry and frame maths for the stage. All inputs are raw media time and full-resolution video px. */

export interface Pt { x: number; y: number }
/** x' = tx + mx * k * x ; y' = ty + k * y */
export interface Sim { k: number; mx: 1 | -1; tx: number; ty: number }

export const applySim = (s: Sim, p: Pt): Pt => ({ x: s.tx + s.mx * s.k * p.x, y: s.ty + s.k * p.y });
/** First a, then b. */
export const compose = (b: Sim, a: Sim): Sim => ({
  k: a.k * b.k, mx: (a.mx * b.mx) as 1 | -1, tx: b.tx + b.mx * b.k * a.tx, ty: b.ty + b.k * a.ty,
});

/** Index of the frame on screen at time t: the last one whose timestamp is not after t. */
export function frameIndexAt(frames: readonly { t: number }[], t: number): number {
  let lo = 0, hi = frames.length - 1;
  if (hi < 0) return -1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (frames[mid]!.t <= t + 1e-4) lo = mid; else hi = mid - 1;
  }
  return lo;
}

/** Where to seek so frame i is shown regardless of rounding: the middle of its display interval. */
export function seekTime(frames: readonly { t: number }[], i: number): number {
  const f = frames[i];
  if (!f) return 0;
  const next = frames[i + 1], prev = frames[i - 1];
  const dt = next ? next.t - f.t : prev ? f.t - prev.t : 1 / 30;
  return f.t + dt / 2;
}

/** Inverse of a TimeMap: the first subject time showing reference time r, or null when it never does. */
export function subjectTimeFor(m: TimeMap, r: number): number | null {
  const n = m.s_t.length;
  for (let k = 0; k < n; k++) {
    const rk = m.r_t[k]!;
    if (rk < r - 1e-6) continue;
    if (k === 0) return rk > r + 0.02 ? null : m.s_t[0]!;
    const r0 = m.r_t[k - 1]!, s0 = m.s_t[k - 1]!, s1 = m.s_t[k]!;
    return rk > r0 ? s0 + ((r - r0) / (rk - r0)) * (s1 - s0) : s1;
  }
  return null;
}

const seen = (f: GhostFrame | undefined): f is GhostFrame & { x: number; y: number } => !!f && f.x != null && f.y != null;

/** Nearest frame that has a bar position. */
export function nearestSeen(frames: readonly GhostFrame[], i: number) {
  for (let d = 0; d < frames.length; d++) {
    const a = frames[i - d], b = frames[i + d];
    if (seen(a)) return a;
    if (seen(b)) return b;
  }
  return null;
}

/** Bar position in the frame of reference used for drawing paths: stabilised when the camera moved. */
export function stable(track: GhostTrack, f: GhostFrame): Pt | null {
  if (!seen(f)) return null;
  return track.camera.compensated && f.cx != null && f.cy != null ? { x: f.cx, y: f.cy } : { x: f.x, y: f.y };
}

/** Shift that carries stabilised coordinates onto the pixels of frame i. */
export function cameraOffset(track: GhostTrack, i: number): Pt {
  if (!track.camera.compensated) return { x: 0, y: 0 };
  const f = nearestSeen(track.frames, i);
  return f && f.cx != null && f.cy != null ? { x: f.x - f.cx, y: f.y - f.cy } : { x: 0, y: 0 };
}

/** Plate centre at the start of the concentric. */
export function anchor(a: RecordingAnalysis, rep: GhostRep): Pt | null {
  const f = nearestSeen(a.track.frames, frameIndexAt(a.track.frames, rep.concentric.start_s));
  return f && stable(a.track, f);
}

const radii = new WeakMap<GhostTrack, number | null>();
export function plateRadius(track: GhostTrack): number | null {
  const hit = radii.get(track);
  if (hit !== undefined) return hit;
  const r = track.frames.flatMap((f) => (f.sy != null && f.sy > 0 ? [f.sy] : [])).sort((a, b) => a - b);
  const mid = r.length ? r[r.length >> 1]! : null;
  radii.set(track, mid);
  return mid;
}

/** Subject px per reference px, and what that rests on. */
export function sizeRatio(s: RecordingAnalysis, r: RecordingAnalysis): { k: number; from: "scale" | "plate" | "none" } {
  const a = s.motion.scale, b = r.motion.scale;
  const sane = (k: number) => Number.isFinite(k) && k > 0.05 && k < 20;
  if (a.unit === b.unit && a.unit !== "px" && sane(b.per_px / a.per_px)) return { k: b.per_px / a.per_px, from: "scale" };
  const rs = plateRadius(s.track), rr = plateRadius(r.track);
  if (rs && rr) {
    const k = (rs / rr) * ((r.track.calibration.plate_diameter_m || 1) / (s.track.calibration.plate_diameter_m || 1));
    if (sane(k)) return { k: s.track.calibration.plate_diameter_m && r.track.calibration.plate_diameter_m ? k : rs / rr, from: "plate" };
  }
  return { k: 1, from: "none" };
}

export interface Registration { k: number; mx: 1 | -1; a: Pt; b: Pt }

/** Reference px to subject px so that both plate centres coincide at the start of the concentric. */
export function registration(reg: Registration, offS: Pt, offR: Pt): Sim {
  return {
    k: reg.k, mx: reg.mx,
    tx: offS.x + reg.a.x - reg.mx * reg.k * (offR.x + reg.b.x),
    ty: offS.y + reg.a.y - reg.k * (offR.y + reg.b.y),
  };
}

/** Largest window around the anchors that both videos can fill, in subject px, relative to the anchor. */
export function commonWindow(reg: Registration, s: { width: number; height: number }, r: { width: number; height: number }) {
  const rl = (reg.mx === 1 ? reg.b.x : r.width - reg.b.x) * reg.k, rr = (reg.mx === 1 ? r.width - reg.b.x : reg.b.x) * reg.k;
  let left = Math.min(reg.a.x, rl), right = Math.min(s.width - reg.a.x, rr);
  const up = Math.min(reg.a.y, reg.b.y * reg.k), down = Math.min(s.height - reg.a.y, (r.height - reg.b.y) * reg.k);
  const h = up + down, max = h * 0.8;
  if (left + right > max) { // landscape clips: keep the lifter, drop the walls
    left = Math.min(left, Math.max(max / 2, max - right));
    right = max - left;
  }
  return { left, right, up, down };
}

/**
 * Part of the subject picture worth filling the stage with: full width, height set by the wanted aspect,
 * never cutting the lifter or the plate at any point of the rep.
 */
export function focusWindow(a: RecordingAnalysis, rep: GhostRep, want: number): { top: number; height: number } {
  const { width: W, height: H } = a.track.video, { lo, hi } = extent(a, rep);
  if (!Number.isFinite(lo)) return { top: 0, height: H };
  const height = Math.min(H, Math.max(W / want, (hi - lo) * 1.16));
  return { top: Math.max(0, Math.min(H - height, (lo + hi) / 2 - height / 2)), height };
}
const extents = new WeakMap<GhostRep, { lo: number; hi: number }>();
/** Highest and lowest px the plate or the lifter reaches in a rep. */
function extent(a: RecordingAnalysis, rep: GhostRep) {
  const hit = extents.get(rep);
  if (hit) return hit;
  const R = plateRadius(a.track) ?? 0;
  let lo = Infinity, hi = -Infinity;
  for (const f of a.track.frames) {
    if (f.t < rep.start_s || f.t > rep.end_s) continue;
    if (f.y != null) { lo = Math.min(lo, f.y - R); hi = Math.max(hi, f.y + R); }
    for (const p of f.pose ?? []) if (p.score > 0.5) { lo = Math.min(lo, p.y); hi = Math.max(hi, p.y); }
  }
  extents.set(rep, { lo, hi });
  return { lo, hi };
}

/** Linear lookup in a raw-time series. Null outside it, or across a gap longer than 0.25 s. */
export function lookup(t: readonly number[], v: readonly number[], at: number, observed?: readonly boolean[]): number | null {
  const n = t.length;
  if (!n || at < t[0]! - 1e-6 || at > t[n - 1]! + 1e-6) return null;
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (t[m]! <= at) lo = m; else hi = m; }
  if (observed && !observed[lo] && !observed[hi]) return null;
  const d = t[hi]! - t[lo]!;
  if (d > 0.25) return null;
  return v[lo]! + (d > 0 ? (at - t[lo]!) / d : 0) * (v[hi]! - v[lo]!);
}
