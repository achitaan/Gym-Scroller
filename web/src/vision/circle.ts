import { type Gray, sample } from "./image";

export interface Circle { x: number; y: number; radius: number; score: number }
export interface Region { x0: number; y0: number; x1: number; y1: number }

const COARSE_HEIGHT = 240;       // working height of the exhaustive pass; the rim is blurred to about 2 px there
const MIN_RADIUS = 0.035;        // of the frame's long side: smaller discs are collars, hubs or far away
const MAX_RADIUS = 0.2;
const COARSE_RAYS = 32;
const FINE_RAYS = 96;
const EDGE_MIN = 5;              // grey levels per pixel; below this is compression noise
const ALIGNED = 0.9;             // cosine between the gradient and the ray
const RIM_BAND = 0.08;           // a ray supports a rim only if that rim is the strongest edge this close to it, in radii
const RIM_TOLERANCE = 0.02;      // in radii
const CONCENTRIC = 0.12;         // hub, rings and rim lie at different depths, so their centres may differ by this much
const OUTER_MIN = 0.35;          // a rim around rings already found needs less support of its own: a third of a turn
const NEARBY = 1.15;             // rims this close in size compete: a near and a far plate merge into one larger outline
const NEARBY_MIN = 0.8;          // so the larger of the two needs nearly the support of the smaller
const OUTER_CLEAR = 0.6;         // with less than this the outer rim may be something else
/** Below the score at which a radius may become a scale, so the lifter is asked to confirm the ring. */
export const DOUBTFUL_SCORE = 0.3;
// A lifter 1.7 m tall who fills even half the frame makes a 0.45 m plate larger than this share of its long side.
const SMALL_RADIUS = 0.055;
const EVEN_SURFACE = 7;          // grey levels: spread around a circle that lies on one painted surface

function shrink(g: Gray): { img: Gray; k: number } {
  const k = Math.max(1, Math.round(Math.min(g.h, g.w) / COARSE_HEIGHT));
  if (k === 1) return { img: g, k };
  const w = Math.floor(g.w / k), h = Math.floor(g.h / k), data = new Float32Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    let s = 0;
    for (let j = 0; j < k; j++) for (let i = 0; i < k; i++) s += g.data[(y * k + j) * g.w + x * k + i]!;
    data[y * w + x] = s / (k * k);
  }
  return { img: { w, h, data }, k };
}

/** Share of the rim showing a radial edge. A mixed polarity is weaker evidence, so the rarer one counts half. */
function rimCoverage(nx: Float32Array, ny: Float32Array, w: number, h: number, cx: number, cy: number, r: number, cos: Float32Array, sin: Float32Array) {
  let inward = 0, outward = 0;
  for (let i = 0; i < cos.length; i++) {
    const x = Math.round(cx + r * cos[i]!), y = Math.round(cy + r * sin[i]!);
    if (x < 0 || y < 0 || x >= w || y >= h) continue;
    const d = nx[y * w + x]! * cos[i]! + ny[y * w + x]! * sin[i]!;
    if (d > ALIGNED) outward++;
    else if (d < -ALIGNED) inward++;
  }
  return (Math.max(inward, outward) + Math.min(inward, outward) / 2) / cos.length;
}

function rays(n: number) {
  const a = Array.from({ length: n }, (_, i) => (i * 2 * Math.PI) / n);
  return { cos: Float32Array.from(a, Math.cos), sin: Float32Array.from(a, Math.sin) };
}
const FINE = rays(FINE_RAYS);

/** Strongest radial step within `reach` pixels of the circle along each ray, located to sub-pixel. */
function rimEdges(g: Gray, x: number, y: number, r: number, reach: number) {
  const { cos, sin } = FINE, found: { x: number; y: number; q: number }[] = [];
  for (let i = 0; i < FINE_RAYS; i++) {
    const c = cos[i]!, s = sin[i]!, px = x + r * c, py = y + r * s;
    if (px < 2 || py < 2 || px > g.w - 3 || py > g.h - 3) continue;
    const step = (q: number) => sample(g, x + (r + q + 1) * c, y + (r + q + 1) * s) - sample(g, x + (r + q - 1) * c, y + (r + q - 1) * s);
    let at = 0, best = 0;
    for (let q = -reach; q <= reach; q += 0.5) { const v = step(q); if (Math.abs(v) > Math.abs(best)) { best = v; at = q; } }
    if (Math.abs(best) < 2 * EDGE_MIN) continue;
    const l = Math.abs(step(at - 0.5)), m = Math.abs(best), n = Math.abs(step(at + 0.5)), den = l - 2 * m + n;
    const q = at + (den < -1e-6 ? Math.max(-0.5, Math.min(0.5, (0.25 * (l - n)) / den)) : 0);
    found.push({ x: x + (r + q) * c, y: y + (r + q) * s, q });
  }
  return found;
}

/** Least-squares circle on the edges found along rays, dropping outliers. Score is the share of rays that support it. */
export function refineCircle(g: Gray, c: Pick<Circle, "x" | "y" | "radius">): Circle | null {
  let { x, y, radius: r } = c;
  for (const band of [0.1, 0.06, 0.04]) {
    // Either polarity counts: the wall can be brighter than the plate and the far plate behind it darker.
    let pts = rimEdges(g, x, y, r, Math.max(2, band * r));
    for (let pass = 0; pass < 3; pass++) {
      if (pts.length < FINE_RAYS / 5) return null;
      const fit = fitCircle(pts);
      if (!fit) return null;
      ({ x, y, r } = fit);
      pts = pts.filter((p) => Math.abs(Math.hypot(p.x - x, p.y - y) - r) < Math.max(1, 0.025 * r));
    }
  }
  if (Math.hypot(x - c.x, y - c.y) > 0.2 * c.radius || Math.abs(r / c.radius - 1) > 0.15) return null;
  const tolerance = Math.max(1, RIM_TOLERANCE * r);
  const support = rimEdges(g, x, y, r, Math.max(4, RIM_BAND * r)).filter((e) => Math.abs(e.q) <= tolerance).length;
  return { x, y, radius: r, score: support / FINE_RAYS };
}

/** True when the picture just outside the circle is one even surface all the way round, as it is outside a plate's hub. */
function sitsOnLargerDisc(g: Gray, c: Circle): boolean {
  for (let f = 1.12; f <= 1.6; f += 0.06) {
    const v: number[] = [];
    for (let i = 0; i < FINE_RAYS; i += 2) v.push(sample(g, c.x + f * c.radius * FINE.cos[i]!, c.y + f * c.radius * FINE.sin[i]!));
    v.sort((a, b) => a - b);
    if (v[Math.floor(v.length * 0.85)]! - v[Math.floor(v.length * 0.15)]! < 2 * EVEN_SURFACE) return true;
  }
  return false;
}

/**
 * Plates show several concentric edges: bore, hub, printed rings, lip and rim. Only the rim has a known diameter, so
 * walk outwards from the best circle and keep the outermost one with support, and admit doubt when it is not clear cut.
 */
function outermost(g: Gray, from: Circle, maxRadius: number): Circle {
  let best = from;
  for (let r = from.radius * 1.08; r <= maxRadius; r *= 1.04) {
    for (const [dx, dy] of [[0, 0], [CONCENTRIC / 2, 0], [-CONCENTRIC / 2, 0], [0, CONCENTRIC / 2], [0, -CONCENTRIC / 2]] as const) {
      const c = refineCircle(g, { x: from.x + dx * r, y: from.y + dy * r, radius: r });
      if (!c || c.score < OUTER_MIN || Math.hypot(c.x - from.x, c.y - from.y) > CONCENTRIC * c.radius) continue;
      const size = c.radius / best.radius;
      if (size < 0.97) continue;
      if (size <= 1.03 ? c.score > best.score : size > NEARBY || c.score > NEARBY_MIN * best.score) best = c;
    }
  }
  const unclear = best !== from && best.score < OUTER_CLEAR;
  const small = best.radius < SMALL_RADIUS * Math.max(g.w, g.h);
  return unclear || small || sitsOnLargerDisc(g, best) ? { ...best, score: Math.min(best.score, DOUBTFUL_SCORE) } : best;
}

function fitCircle(p: { x: number; y: number }[]) {
  const n = p.length;
  const mx = p.reduce((s, q) => s + q.x, 0) / n, my = p.reduce((s, q) => s + q.y, 0) / n;
  let uu = 0, uv = 0, vv = 0, uz = 0, vz = 0, z = 0;
  for (const q of p) {
    const u = q.x - mx, v = q.y - my, s = u * u + v * v;
    uu += u * u; uv += u * v; vv += v * v; uz += u * s; vz += v * s; z += s;
  }
  const det = uu * vv - uv * uv;
  if (det < 1e-6) return null;
  const a = (vv * uz - uv * vz) / det / 2, b = (uu * vz - uv * uz) / det / 2;
  return { x: mx + a, y: my + b, r: Math.sqrt(a * a + b * b + z / n) };
}

/**
 * Rim of the plate whose centre lies in `region` and, when `inside` is given, that contains that point.
 * Null when no circle has `minScore` support. A score of DOUBTFUL_SCORE or less means the ring needs confirming.
 */
export function findCircle(g: Gray, region: Region, minScore: number, inside?: { x: number; y: number }): Circle | null {
  const { img, k } = shrink(g), { w, h, data } = img;
  const nx = new Float32Array(w * h), ny = new Float32Array(w * h);
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
    const i = y * w + x;
    const gx = (data[i + 1]! - data[i - 1]!) / 2, gy = (data[i + w]! - data[i - w]!) / 2, m = Math.hypot(gx, gy);
    if (m > EDGE_MIN) { nx[i] = gx / m; ny[i] = gy / m; }
  }
  const { cos, sin } = rays(COARSE_RAYS), long = Math.max(w, h);
  const tap = inside && { x: (inside.x + 0.5) / k - 0.5, y: (inside.y + 0.5) / k - 0.5 };
  const x0 = Math.max(0, region.x0 / k), x1 = Math.min(w - 1, region.x1 / k);
  const y0 = Math.max(0, region.y0 / k), y1 = Math.min(h - 1, region.y1 / k);
  const cands: Circle[] = [];
  for (let r = MIN_RADIUS * long; r <= MAX_RADIUS * long; r += 1) {
    const step = Math.max(1, r / 24);
    let best: Circle | null = null;
    for (let y = y0; y <= y1; y += step) for (let x = x0; x <= x1; x += step) {
      const off = tap ? Math.hypot(x - tap.x, y - tap.y) / r : 0;
      if (off > 0.9) continue;
      const s = rimCoverage(nx, ny, w, h, x, y, r, cos, sin) * (1 - 0.15 * off);
      if (!best || s > best.score) best = { x, y, radius: r, score: s };
    }
    if (best) cands.push(best);
  }
  const top = Math.max(0, ...cands.map((c) => c.score));
  let best: Circle | null = null;
  for (const c of cands) {
    if (c.score < Math.max(0.3, 0.6 * top)) continue;
    const fine = refineCircle(g, { x: (c.x + 0.5) * k - 0.5, y: (c.y + 0.5) * k - 0.5, radius: c.radius * k });
    if (fine && fine.score >= minScore && (!best || fine.score > best.score)) best = fine;
  }
  return best && outermost(g, best, MAX_RADIUS * Math.max(g.w, g.h));
}
