import type { TrackedFrame } from "@/contracts";
import { type Gray, pyramid, sample } from "./image";

/** All coordinates are pixels of the working frame; integer coordinates are pixel centres. */
export interface BarObservation {
  x: number | null; y: number | null; radius: number | null; score: number;
  /** How far the picture has moved since the seed frame because the camera did. Null when the background cannot tell. */
  camera?: Shift | null;
}
export interface Shift { x: number; y: number }

interface Pose { x: number; y: number; r: number; a: number }

const LEVELS = 5;
const WINDOW = 7;               // half window; 15 px spans the lettering on a plate at working size
const MAX_ITERS = 12;
const GRID = 9;                 // at most GRID^2 flow points, one per cell, so they cover the whole face
const MIN_POINTS = 6;           // three times the two points a similarity needs
const FB_MAX_PX = 0.7;          // forward-backward disagreement above this marks a bad point
const INLIER_PX = 1.5;
const PATCH = 56;               // template samples per side
const PATCH_COARSE = 18;
const PATCH_EXTENT = 1.1;       // in radii: just past the rim, so the rim itself is in the template
const KEEP_NCC = 0.55;          // correlation with the seed below this is no longer evidence of the same plate
const REACQUIRE_NCC = 0.7;      // stricter: a search has many more chances to match something wrong
const MAX_SCALE_STEP = 0.12;    // relative radius change allowed within one frame
const MAX_SCALE_TOTAL = 1.5;    // relative radius change allowed over the whole set
const MIN_VISIBLE = 0.75;       // share of the disc that must be inside the frame
// 4 m/s is faster than a competition powerlift moves the bar; a radius is 0.225 m on a full-size plate.
const MAX_SPEED_RADII = 4 / 0.225;
const SEARCH_ANGLES = 8;
const STEADY_MIN_SHARE = 0.95;  // of frames with a known camera position; correcting only some would invent movement
const CAMERA_CELL = 34;         // px between background points; a phone-shaped frame has a few hundred cells
const CAMERA_POINTS = 40;
const CAMERA_LEVELS = 2;        // starting from the last offset, this follows about 15 px of new shake a frame
const CAMERA_CLEAR_RADII = 1.5; // columns this close to the bar belong to the lifter
const CAMERA_AGREE_PX = 0.6;    // background points move together to well under a pixel; people do not
const CAMERA_MIN_POINTS = 10;
const CAMERA_MIN_SHARE = 0.5;   // the background must be the majority of what was followed, or it is not the background
const CAMERA_MIN_SPREAD = 0.4;  // of the frame's height or width: one object moving as a whole is smaller than that

interface Template {
  n: number;
  u: Float32Array;              // unit-disc coordinates
  v: Float32Array;
  values: Float32Array;         // zero mean, unit variance
}

function levelFor(pyr: Gray[], spacing: number): number {
  let l = 0;
  while (l + 1 < pyr.length && spacing / 2 ** l > 2) l++;
  return l;
}

function sampleDisc(pyr: Gray[], p: Pose, t: Pick<Template, "n" | "u" | "v">, du: number, dv: number, out: Float32Array) {
  const level = levelFor(pyr, (2 * PATCH_EXTENT * p.r) / t.n);
  const g = pyr[level]!, k = 1 / 2 ** level;
  const c = Math.cos(p.a) * p.r, s = Math.sin(p.a) * p.r;
  for (let i = 0; i < t.u.length; i++) {
    const u = t.u[i]! + du, v = t.v[i]! + dv;
    out[i] = sample(g, (p.x + c * u - s * v) * k, (p.y + s * u + c * v) * k);
  }
}

/** Returns the standard deviation removed. */
function normalise(a: Float32Array): number {
  let mean = 0;
  for (const v of a) mean += v;
  mean /= a.length;
  let ss = 0;
  for (const v of a) ss += (v - mean) ** 2;
  const sd = Math.sqrt(ss / a.length);
  const k = sd > 1e-3 ? 1 / sd : 0;
  for (let i = 0; i < a.length; i++) a[i] = (a[i]! - mean) * k;
  return sd;
}

function makeTemplate(pyr: Gray[], p: Pose, n: number): Template {
  const us: number[] = [], vs: number[] = [];
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const u = ((i + 0.5) / n * 2 - 1) * PATCH_EXTENT, v = ((j + 0.5) / n * 2 - 1) * PATCH_EXTENT;
    if (u * u + v * v <= PATCH_EXTENT ** 2) { us.push(u); vs.push(v); }
  }
  const t = { n, u: Float32Array.from(us), v: Float32Array.from(vs), values: new Float32Array(us.length) };
  sampleDisc(pyr, p, t, 0, 0, t.values);
  normalise(t.values);
  return t;
}

function solve(A: number[][], b: number[]): number[] | null {
  const n = b.length;
  for (let i = 0; i < n; i++) {
    let m = i;
    for (let r = i + 1; r < n; r++) if (Math.abs(A[r]![i]!) > Math.abs(A[m]![i]!)) m = r;
    [A[i], A[m]] = [A[m]!, A[i]!];
    [b[i], b[m]] = [b[m]!, b[i]!];
    const d = A[i]![i]!;
    if (Math.abs(d) < 1e-9) return null;
    for (let r = i + 1; r < n; r++) {
      const f = A[r]![i]! / d;
      for (let c = i; c < n; c++) A[r]![c]! -= f * A[i]![c]!;
      b[r]! -= f * b[i]!;
    }
  }
  for (let i = n - 1; i >= 0; i--) {
    for (let c = i + 1; c < n; c++) b[i]! -= A[i]![c]! * b[c]!;
    b[i]! /= A[i]![i]!;
  }
  return b;
}

/**
 * Gauss-Newton alignment of the seed appearance to the current frame (shift, scale, spin), with brightness and
 * contrast normalised out. Being tied to the seed rather than to the last frame is what stops slow drift.
 */
function align(pyr: Gray[], t: Template, start: Pose, iters: number): { pose: Pose; ncc: number } {
  const n = t.u.length, h = PATCH_EXTENT / t.n;
  const cur = new Float32Array(n), l = new Float32Array(n), r = new Float32Array(n), up = new Float32Array(n), dn = new Float32Array(n);
  let p = { ...start }, best = p, bestNcc = -1;
  for (let it = 0; it <= iters; it++) {
    sampleDisc(pyr, p, t, 0, 0, cur);
    const sd = normalise(cur);
    let ncc = 0;
    for (let i = 0; i < n; i++) ncc += cur[i]! * t.values[i]!;
    ncc /= n;
    if (ncc > bestNcc) { bestNcc = ncc; best = p; }
    else if (it > 2 && ncc < bestNcc - 0.02) break;
    if (it === iters || sd < 1e-3) break;
    sampleDisc(pyr, p, t, -h, 0, l); sampleDisc(pyr, p, t, h, 0, r);
    sampleDisc(pyr, p, t, 0, -h, up); sampleDisc(pyr, p, t, 0, h, dn);
    const k = 1 / (2 * h * sd);
    const A = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], b = [0, 0, 0, 0];
    const j = [0, 0, 0, 0];
    for (let i = 0; i < n; i++) {
      const gu = (r[i]! - l[i]!) * k, gv = (dn[i]! - up[i]!) * k;
      j[0] = gu; j[1] = gv;
      j[2] = gu * t.u[i]! + gv * t.v[i]!;
      j[3] = gv * t.u[i]! - gu * t.v[i]!;
      const e = t.values[i]! - cur[i]!;
      for (let q = 0; q < 4; q++) {
        b[q]! += j[q]! * e;
        for (let w = 0; w < 4; w++) A[q]![w]! += j[q]! * j[w]!;
      }
    }
    // Damping keeps spin and scale still when a plain plate gives no evidence about them.
    for (let q = 0; q < 4; q++) A[q]![q]! += 1e-3 * n;
    const d = solve(A, b);
    if (!d) break;
    const c = Math.cos(p.a) * p.r, s = Math.sin(p.a) * p.r;
    const dx = c * d[0]! - s * d[1]!, dy = s * d[0]! + c * d[1]!;
    p = {
      x: p.x + dx, y: p.y + dy,
      r: p.r * Math.exp(Math.max(-0.1, Math.min(0.1, d[2]!))),
      a: p.a + Math.max(-0.3, Math.min(0.3, d[3]!)),
    };
    if (Math.hypot(dx, dy) < 0.005 && Math.abs(d[2]!) < 1e-4) iters = it + 1;
  }
  return { pose: best, ncc: bestNcc };
}

/** Pyramidal Lucas-Kanade for one point. Returns null when the texture cannot fix a 2D motion or the point leaves. */
export function flowPoint(prev: Gray[], cur: Gray[], x: number, y: number, gx: number, gy: number, levels = 4): [number, number] | null {
  const size = 2 * WINDOW + 1, n = size * size;
  const I = new Float32Array(n), Ix = new Float32Array(n), Iy = new Float32Array(n);
  const top = Math.min(levels, prev.length) - 1;
  let dx = gx / 2 ** top, dy = gy / 2 ** top;
  for (let l = top; l >= 0; l--) {
    const P = prev[l]!, C = cur[l]!, px = x / 2 ** l, py = y / 2 ** l;
    let a = 0, b = 0, c = 0, i = 0;
    for (let v = -WINDOW; v <= WINDOW; v++) for (let u = -WINDOW; u <= WINDOW; u++, i++) {
      const X = px + u, Y = py + v;
      I[i] = sample(P, X, Y);
      const ix = (sample(P, X + 1, Y) - sample(P, X - 1, Y)) / 2, iy = (sample(P, X, Y + 1) - sample(P, X, Y - 1)) / 2;
      Ix[i] = ix; Iy[i] = iy;
      a += ix * ix; b += ix * iy; c += iy * iy;
    }
    const det = a * c - b * b;
    const minEig = (a + c - Math.sqrt((a - c) ** 2 + 4 * b * b)) / 2 / n;
    if (minEig > 0.5) {
      for (let it = 0; it < MAX_ITERS; it++) {
        let ex = 0, ey = 0;
        i = 0;
        for (let v = -WINDOW; v <= WINDOW; v++) for (let u = -WINDOW; u <= WINDOW; u++, i++) {
          const e = I[i]! - sample(C, px + dx + u, py + dy + v);
          ex += e * Ix[i]!; ey += e * Iy[i]!;
        }
        const sx = (c * ex - b * ey) / det, sy = (a * ey - b * ex) / det;
        dx += sx; dy += sy;
        if (sx * sx + sy * sy < 1e-4) break;
      }
    } else if (l === 0) return null;
    if (l > 0) { dx *= 2; dy *= 2; }
  }
  const nx = x + dx, ny = y + dy, g = cur[0]!;
  return nx < 0 || ny < 0 || nx > g.w - 1 || ny > g.h - 1 ? null : [nx, ny];
}

/**
 * Takes camera movement out of the bar and the pose together, so that a shaking hand does not become bar speed.
 * `shifts` are in working pixels, `scale` is source pixels per working pixel and `frames` are in time order.
 * Changes nothing and returns false when the background was not followed for long enough.
 */
export function steady(frames: TrackedFrame[], shifts: ReadonlyMap<TrackedFrame, Shift | null>, scale: number): boolean {
  const known = frames.flatMap((f) => { const s = shifts.get(f); return s ? [{ t: f.t, ...s }] : []; });
  if (!known.length || known.length < STEADY_MIN_SHARE * frames.length) return false;
  let i = 0;
  for (const f of frames) {
    while (i + 1 < known.length && known[i + 1]!.t <= f.t) i++;
    const a = known[i]!, b = known[Math.min(i + 1, known.length - 1)]!;
    const u = b.t > a.t ? Math.min(1, Math.max(0, (f.t - a.t) / (b.t - a.t))) : 0;
    const dx = (a.x + (b.x - a.x) * u) * scale, dy = (a.y + (b.y - a.y) * u) * scale;
    if (f.bar.x != null && f.bar.y != null) f.bar = { ...f.bar, x: f.bar.x - dx, y: f.bar.y - dy };
    if (f.pose) f.pose = f.pose.map((p) => ({ ...p, x: p.x - dx, y: p.y - dy }));
  }
  return true;
}

/** Strongest corner in each cell of a grid, among the places `allowed`. */
function corners(g: Gray, x0: number, y0: number, cols: number, rows: number, cell: number, allowed: (x: number, y: number) => boolean) {
  const out: { at: [number, number]; strength: number }[] = [];
  const step = Math.max(1, cell / 5);
  for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
    let best = 4, at: [number, number] | null = null;
    for (let v = step / 2; v < cell; v += step) for (let u = step / 2; u < cell; u += step) {
      const x = x0 + i * cell + u, y = y0 + j * cell + v;
      if (x < 4 || y < 4 || x > g.w - 5 || y > g.h - 5 || !allowed(x, y)) continue;
      let a = 0, b = 0, c = 0;
      for (let q = -2; q <= 2; q += 2) for (let w = -2; w <= 2; w += 2) {
        const ix = sample(g, x + w + 1, y + q) - sample(g, x + w - 1, y + q);
        const iy = sample(g, x + w, y + q + 1) - sample(g, x + w, y + q - 1);
        a += ix * ix; b += ix * iy; c += iy * iy;
      }
      const e = (a + c - Math.sqrt((a - c) ** 2 + 4 * b * b)) / 18;
      if (e > best) { best = e; at = [x, y]; }
    }
    if (at) out.push({ at, strength: best });
  }
  return out;
}

const facePoints = (g: Gray, p: Pose) =>
  corners(g, p.x - p.r, p.y - p.r, GRID, GRID, (2 * p.r) / GRID, (x, y) => (x - p.x) ** 2 + (y - p.y) ** 2 <= (0.95 * p.r) ** 2)
    .map((c) => c.at);

const median = (v: number[]) => { const s = [...v].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2; };

/**
 * How far the camera has moved since the seed frame, from background points away from the lifter. Every frame is
 * compared with the seed frame itself, so the estimate does not drift.
 */
class CameraShift {
  private readonly points: [number, number][];
  private last: Shift = { x: 0, y: 0 };

  constructor(private readonly seed: Gray[], bar: Pose) {
    const g = seed[0]!, clear = CAMERA_CLEAR_RADII * bar.r;
    this.points = corners(g, 0, 0, Math.floor(g.w / CAMERA_CELL), Math.floor(g.h / CAMERA_CELL), CAMERA_CELL, (x) => Math.abs(x - bar.x) > clear)
      .sort((a, b) => b.strength - a.strength).slice(0, CAMERA_POINTS).map((c) => c.at);
  }

  update(cur: Gray[]): Shift | null {
    if (this.points.length < CAMERA_MIN_POINTS) return null;
    const moved: Match[] = [];
    for (const [x, y] of this.points) {
      const q = flowPoint(this.seed, cur, x, y, this.last.x, this.last.y, CAMERA_LEVELS);
      if (q) moved.push([x, y, q[0] - x, q[1] - y]);
    }
    let agree: Match[] = [];
    for (const [, , dx, dy] of moved) {
      const near = moved.filter((m) => Math.hypot(m[2] - dx, m[3] - dy) < CAMERA_AGREE_PX);
      if (near.length > agree.length) agree = near;
    }
    if (agree.length < CAMERA_MIN_POINTS || agree.length < CAMERA_MIN_SHARE * moved.length) return null;
    const span = (i: 0 | 1) => { const v = agree.map((m) => m[i]); return Math.max(...v) - Math.min(...v); };
    const g = cur[0]!;
    if (span(0) < CAMERA_MIN_SPREAD * g.w && span(1) < CAMERA_MIN_SPREAD * g.h) return null;
    return (this.last = { x: median(agree.map((m) => m[2])), y: median(agree.map((m) => m[3])) });
  }
}

type Match = [number, number, number, number];

/** Similarity q = c + M(p - origin) + d, by exhaustive-enough pair sampling and least squares on the inliers. */
function fitSimilarity(m: Match[], ox: number, oy: number) {
  const fit = (set: Match[]) => {
    let mx = 0, my = 0, qx = 0, qy = 0;
    for (const [x, y, u, v] of set) { mx += x; my += y; qx += u; qy += v; }
    const n = set.length;
    mx /= n; my /= n; qx /= n; qy /= n;
    let a = 0, b = 0, d = 0;
    for (const [x, y, u, v] of set) {
      const X = x - mx, Y = y - my, U = u - qx, V = v - qy;
      a += X * U + Y * V; b += X * V - Y * U; d += X * X + Y * Y;
    }
    if (d < 1) return null;
    a /= d; b /= d;
    return { a, b, tx: qx - a * mx + b * my, ty: qy - b * mx - a * my };
  };
  const inliers = (s: { a: number; b: number; tx: number; ty: number }) =>
    m.filter(([x, y, u, v]) => Math.hypot(s.a * x - s.b * y + s.tx - u, s.b * x + s.a * y + s.ty - v) < INLIER_PX);
  let best: Match[] = [];
  const stride = Math.max(1, Math.floor((m.length * (m.length - 1)) / 2 / 150));
  let k = 0;
  for (let i = 0; i < m.length; i++) for (let j = i + 1; j < m.length; j++) {
    if (k++ % stride) continue;
    const s = fit([m[i]!, m[j]!]);
    if (!s) continue;
    const scale = Math.hypot(s.a, s.b);
    if (Math.abs(scale - 1) > MAX_SCALE_STEP) continue;
    const set = inliers(s);
    if (set.length > best.length) best = set;
  }
  if (best.length < MIN_POINTS) return null;
  const s = fit(best);
  if (!s) return null;
  return {
    x: s.a * ox - s.b * oy + s.tx, y: s.b * ox + s.a * oy + s.ty,
    scale: Math.hypot(s.a, s.b), angle: Math.atan2(s.b, s.a), inliers: best.length,
  };
}

/**
 * Follows one plate through consecutive frames. Optical flow carries it from frame to frame; alignment to the seed
 * appearance removes drift and decides whether the plate is still there at all.
 */
export class BarTracker {
  private prev: Gray[];
  private pose: Pose;
  private lastT: number;
  private velocity: [number, number] = [0, 0];
  private lost = false;
  private readonly seedRadius: number;
  private readonly fine: Template;
  private readonly coarse: Template;
  private readonly camera: CameraShift;

  constructor(frame: Gray, seed: { x: number; y: number; radius: number }, t: number) {
    this.prev = pyramid(frame, LEVELS);
    this.pose = { x: seed.x, y: seed.y, r: seed.radius, a: 0 };
    this.seedRadius = seed.radius;
    this.lastT = t;
    this.fine = makeTemplate(this.prev, this.pose, PATCH);
    this.coarse = makeTemplate(this.prev, this.pose, PATCH_COARSE);
    this.camera = new CameraShift(this.prev, this.pose);
  }

  /** `t` may run backwards; only the size of the step matters. */
  update(frame: Gray, t: number): BarObservation {
    const cur = pyramid(frame, LEVELS);
    const dt = Math.max(1e-3, Math.abs(t - this.lastT));
    const found = this.lost ? this.search(cur, dt) : this.follow(cur, dt);
    this.prev = cur;
    const camera = this.camera.update(cur);
    if (!found) {
      this.lost = true;
      this.velocity = [0, 0];
      return { x: null, y: null, radius: null, score: 0, camera };
    }
    this.velocity = this.lost ? [0, 0] : [(found.pose.x - this.pose.x) / dt, (found.pose.y - this.pose.y) / dt];
    this.pose = found.pose;
    this.lost = false;
    this.lastT = t;
    return { x: found.pose.x, y: found.pose.y, radius: found.pose.r, score: Math.min(1, Math.max(0, found.ncc)), camera };
  }

  private follow(cur: Gray[], dt: number) {
    const p = this.pose, gx = this.velocity[0] * dt, gy = this.velocity[1] * dt;
    const matches: Match[] = [];
    for (const [x, y] of facePoints(this.prev[0]!, p)) {
      const q = flowPoint(this.prev, cur, x, y, gx, gy);
      if (!q) continue;
      const back = flowPoint(cur, this.prev, q[0], q[1], x - q[0], y - q[1]);
      if (back && Math.hypot(back[0] - x, back[1] - y) < FB_MAX_PX) matches.push([x, y, q[0], q[1]]);
    }
    const s = matches.length >= MIN_POINTS ? fitSimilarity(matches, p.x, p.y) : null;
    const starts: Pose[] = [{ ...p, x: p.x + gx, y: p.y + gy }];
    if (s) starts.unshift({ x: s.x, y: s.y, r: p.r * s.scale, a: p.a + s.angle });
    for (const start of starts) {
      const hit = this.verify(cur, start, KEEP_NCC, dt);
      if (hit) return hit;
    }
    return this.search(cur, dt);
  }

  private verify(cur: Gray[], start: Pose, minNcc: number, dt: number) {
    const rough = align(cur, this.coarse, start, 8);
    const hit = align(cur, this.fine, rough.pose, 10);
    const { x, y, r } = hit.pose, g = cur[0]!;
    if (hit.ncc < minNcc) return null;
    if (Math.max(r / this.seedRadius, this.seedRadius / r) > MAX_SCALE_TOTAL) return null;
    if (Math.hypot(x - this.pose.x, y - this.pose.y) > this.reach(dt)) return null;
    const visX = Math.min(x + r, g.w) - Math.max(x - r, 0), visY = Math.min(y + r, g.h) - Math.max(y - r, 0);
    if (visX < 2 * r * MIN_VISIBLE || visY < 2 * r * MIN_VISIBLE) return null;
    return hit;
  }

  private reach(dt: number) {
    return this.pose.r * (0.25 + MAX_SPEED_RADII * dt);
  }

  /** Look for the seed appearance everywhere the bar could physically have got to since it was last seen. */
  private search(cur: Gray[], dt: number) {
    const p = this.pose, reach = this.reach(dt);
    const g = cur[0]!, step = Math.max(1, p.r / 5);
    const buf = new Float32Array(this.coarse.u.length);
    const x0 = Math.max(p.r * 0.5, p.x - reach), x1 = Math.min(g.w - p.r * 0.5, p.x + reach);
    const y0 = Math.max(p.r * 0.5, p.y - reach), y1 = Math.min(g.h - p.r * 0.5, p.y + reach);
    const hits: { pose: Pose; ncc: number }[] = [];
    for (let k = 0; k < SEARCH_ANGLES; k++) {
      const a = p.a + (k * 2 * Math.PI) / SEARCH_ANGLES;
      for (let y = y0; y <= y1; y += step) for (let x = x0; x <= x1; x += step) {
        const pose = { x, y, r: p.r, a };
        sampleDisc(cur, pose, this.coarse, 0, 0, buf);
        normalise(buf);
        let ncc = 0;
        for (let i = 0; i < buf.length; i++) ncc += buf[i]! * this.coarse.values[i]!;
        ncc /= buf.length;
        if (ncc > 0.25) hits.push({ pose, ncc });
      }
    }
    hits.sort((a, b) => b.ncc - a.ncc);
    let best: { pose: Pose; ncc: number } | null = null;
    for (const h of hits.slice(0, 6)) {
      const v = this.verify(cur, h.pose, REACQUIRE_NCC, dt);
      if (v && (!best || v.ncc > best.ncc)) best = v;
    }
    return best;
  }
}
