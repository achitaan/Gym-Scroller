import type { TimeMap } from "./contracts.gen";

/** Raw reference time to show at raw subject time t. `held` = the reference has no matching moment. */
export function mapTime(m: TimeMap, t: number): { t: number; held: boolean; slope: number } {
  const s = m.s_t, r = m.r_t, n = s.length;
  if (n === 0) return { t: 0, held: true, slope: 0 };
  if (t <= s[0]!) return { t: r[0]!, held: t < s[0]! - 1e-6 || !!m.held[0], slope: 0 };
  if (t >= s[n - 1]!) return { t: r[n - 1]!, held: t > s[n - 1]! + 1e-6 || !!m.held[n - 1], slope: 0 };
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (s[mid]! <= t) lo = mid; else hi = mid; }
  const ds = s[hi]! - s[lo]!, k = ds > 0 ? (t - s[lo]!) / ds : 0;
  return { t: r[lo]! + k * (r[hi]! - r[lo]!), held: !!m.held[lo] && !!m.held[hi], slope: ds > 0 ? (r[hi]! - r[lo]!) / ds : 0 };
}
