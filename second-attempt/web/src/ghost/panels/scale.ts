/** Pure chart geometry: scales, ticks, gaps. No DOM. */
export type Nums = readonly (number | null | undefined)[];
export type Scale = { (v: number): number; invert: (px: number) => number; domain: readonly [number, number] };

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
export const isNum = (v: number | null | undefined): v is number => v != null && Number.isFinite(v);

export function linear(domain: readonly [number, number], range: readonly [number, number]): Scale {
  const [a, b] = domain, [p, q] = range, d = b - a || 1, r = q - p || 1;
  const f = (v: number) => p + ((v - a) / d) * r;
  return Object.assign(f, { invert: (px: number) => a + ((px - p) / r) * d, domain });
}

/** Round ticks inside [lo, hi], at most about `count`. */
export function ticks(lo: number, hi: number, count = 4): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / Math.max(1, count), mag = 10 ** Math.floor(Math.log10(raw)), n = raw / mag;
  const step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
  const out: number[] = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push(Number((i * step).toPrecision(12)));
  return out;
}

export function extent(series: Nums[], pad = 0.06, include: number[] = []): [number, number] {
  let lo = Infinity, hi = -Infinity;
  const eat = (v: number | null | undefined) => { if (isNum(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } };
  series.forEach((s) => s.forEach(eat));
  include.forEach(eat);
  if (lo > hi) return [0, 1];
  const span = hi - lo || Math.abs(hi) || 1;
  return [lo - span * pad, hi + span * pad];
}

/** Index runs [first, last] where every given series has a value. A null always ends a run. */
export function runs(n: number, ...series: Nums[]): [number, number][] {
  const out: [number, number][] = [];
  let from = -1;
  for (let i = 0; i <= n; i++) {
    const ok = i < n && series.every((s) => isNum(s[i]));
    if (ok && from < 0) from = i;
    if (!ok && from >= 0) { out.push([from, i - 1]); from = -1; }
  }
  return out;
}

const pt = (x: number, y: number) => `${x.toFixed(1)} ${y.toFixed(1)}`;

/** One subpath per run. A run of one sample becomes a zero-length stroke, a dot with round caps. */
export function linePath(xs: Nums, ys: Nums, sx: (v: number) => number, sy: (v: number) => number): string {
  return runs(xs.length, xs, ys).map(([a, b]) => {
    let d = "";
    for (let i = a; i <= b; i++) d += (i === a ? "M" : "L") + pt(sx(xs[i]!), sy(ys[i]!));
    return a === b ? `${d}h0` : d;
  }).join("");
}

export function ribbonPath(xs: Nums, lo: Nums, hi: Nums, sx: (v: number) => number, sy: (v: number) => number): string {
  return runs(xs.length, xs, lo, hi).filter(([a, b]) => b > a).map(([a, b]) => {
    let d = "";
    for (let i = a; i <= b; i++) d += (i === a ? "M" : "L") + pt(sx(xs[i]!), sy(hi[i]!));
    for (let i = b; i >= a; i--) d += "L" + pt(sx(xs[i]!), sy(lo[i]!));
    return d + "Z";
  }).join("");
}

export const offset = (v: Nums, s: Nums, k: number): (number | null)[] =>
  v.map((x, i) => { const e = s[i]; return isNum(x) && isNum(e) ? x + k * e : null; });

/** Linear lookup in an increasing series. Null outside it or when either neighbour is missing. */
export function sampleAt(ts: Nums, vs: Nums, t: number): number | null {
  const k = locate(ts, t);
  if (k == null) return null;
  const i = Math.floor(k), f = k - i, a = vs[i];
  if (!isNum(a)) return null;
  if (f < 1e-9) return a;
  const b = vs[i + 1];
  return isNum(b) ? a + f * (b - a) : null;
}

/** Fractional index of t. Handles series that are only piecewise increasing (phase axis of a deadlift). */
export function locate(ts: Nums, t: number): number | null {
  for (let i = 0; i < ts.length; i++) {
    const a = ts[i];
    if (!isNum(a)) continue;
    if (Math.abs(a - t) < 1e-9) return i;
    const b = ts[i + 1];
    if (isNum(b) && a < t && t < b) return i + (t - a) / (b - a);
  }
  return null;
}

export function nearestIndex(xs: readonly number[], u: number): number {
  let best = 0;
  for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i]! - u) < Math.abs(xs[best]! - u)) best = i;
  return best;
}
