/** The three clocks: comparison axis, subject raw seconds, reference raw seconds. Pure. */
import type { Comparison, Curve, GhostRep, PhaseSpan, RecordingAnalysis, RepRef } from "../contracts.gen";
import { clamp, isNum, locate, nearestIndex, type Nums } from "./scale";

type Axis = Pick<Comparison, "axis" | "grid">;

/** Axis value -> raw seconds of a curve: the seek target of a click on any axis. */
export function axisToRaw(c: Axis, t: Nums, u: number): number | null {
  const g = c.grid, n = g.length;
  if (!n) return null;
  if (c.axis === "time_s") {
    // A constant offset, so a click inside a tracking gap still lands on its exact frame.
    const k = t.findIndex(isNum);
    return k < 0 ? null : t[k]! + clamp(u, g[0]!, g[n - 1]!) - g[k]!;
  }
  let hi = g.findIndex((v) => v >= u);
  if (hi < 0) hi = n - 1;
  const lo = Math.max(0, u < g[hi]! ? hi - 1 : hi), a = t[lo], b = t[hi];
  if (isNum(a) && isNum(b) && b >= a) return lo === hi ? a : a + ((u - g[lo]!) / (g[hi]! - g[lo]!)) * (b - a);
  // Not reached or not observed: the closest grid point the lifter did reach.
  let best: number | null = null, d = Infinity;
  for (let i = 0; i < n; i++) if (isNum(t[i]) && Math.abs(g[i]! - u) < d) { d = Math.abs(g[i]! - u); best = t[i]!; }
  return best;
}

/** Raw seconds of a curve -> axis value. Null when that moment is not on the axis. */
export function rawToAxis(c: Axis, t: Nums, raw: number): number | null {
  const g = c.grid, n = g.length;
  if (!n) return null;
  if (c.axis === "time_s") {
    const k = t.findIndex(isNum);
    if (k < 0) return null;
    const u = g[k]! + raw - t[k]!;
    return u < g[0]! - 1e-6 || u > g[n - 1]! + 1e-6 ? null : u;
  }
  const k = locate(t, raw);
  if (k == null) return null;
  const i = Math.floor(k), a = g[i]!, b = g[Math.min(n - 1, i + 1)]!;
  return a + (k - i) * (b - a);
}

/** Series value at an axis position; null next to a gap. */
export function valueAt(grid: readonly number[], v: Nums, u: number): number | null {
  const n = grid.length;
  if (!n || u < grid[0]! - 1e-9 || u > grid[n - 1]! + 1e-9) return null;
  let i = nearestIndex(grid, u);
  if (grid[i]! > u && i > 0) i--;
  const a = v[i], b = v[Math.min(n - 1, i + 1)], w = grid[Math.min(n - 1, i + 1)]! - grid[i]!;
  if (!isNum(a)) return null;
  if (w <= 0 || u - grid[i]! < 1e-9) return a;
  return isNum(b) ? a + ((u - grid[i]!) / w) * (b - a) : null;
}

/** Seek target for grid index k. A click on the reference uses the same k, so both land on matched frames. */
export const seekIndex = (c: Axis, subject: Curve, k: number) => axisToRaw(c, subject.t, c.grid[k] ?? 0);

export const rep = (analyses: Record<string, RecordingAnalysis>, ref: RepRef): GhostRep | undefined =>
  analyses[ref.recording_id]?.reps.find((r) => r.index === ref.rep);

/** Axis title without the backend's grid jargon. */
export const axisTitle = (c: Pick<Comparison, "axis" | "axis_label">) =>
  c.axis === "phase" ? "Share of each phase" : c.axis === "height" ? "Height in the lift, %" : c.axis_label;

/** A failed rep's heights are shares of what it reached; bring them to the travel of a completed rep. */
export function fullTravel(r: GhostRep, others: (GhostRep | undefined)[]): number | null {
  if (r.outcome !== "failed") return 1;
  const full = others.find((o) => o && o !== r && o.outcome === "completed" && isNum(o.rom.value) && o.rom.unit === r.rom.unit)?.rom.value;
  return full && isNum(r.rom.value) ? Math.min(1, r.rom.value / full) : null;
}

export interface Region { u0: number; u1: number; label: string; name: string }

export function phaseRegions(c: Axis, t: Nums, r: GhostRep | undefined): Region[] {
  const g = c.grid, lo = g[0] ?? 0, hi = g[g.length - 1] ?? 1;
  const names = { eccentric: "Lowering", pause: "Pause", concentric: "Lift" } as const;
  if (c.axis === "height") return [];
  if (c.axis === "phase") return (["eccentric", "pause", "concentric"] as const)
    .map((name, i) => {
      const seen = g.some((u, k) => u > i + 0.02 && u < i + 0.98 && isNum(t[k]));
      return { u0: Math.max(lo, i), u1: Math.min(hi, i + 1), label: seen ? names[name] : name === "pause" ? "No pause" : `${names[name]}, not observed`, name };
    })
    .filter((p) => p.u1 > p.u0);
  if (!r) return [];
  const k = t.findIndex(isNum);
  if (k < 0) return [];
  const map = (raw: number) => clamp(g[k]! + raw - t[k]!, lo, hi);
  return (["eccentric", "pause", "concentric"] as const).flatMap((name) => {
    const s: PhaseSpan | null = r[name];
    if (!s) return [];
    const u0 = map(s.start_s), u1 = map(s.end_s);
    return u1 > u0 ? [{ u0, u1, label: names[name], name }] : [];
  });
}

/** Sticking region of a rep in axis units. */
export function stickingOnAxis(c: Axis, t: Nums, r: GhostRep | undefined): { u0: number; um: number; u1: number } | null {
  const s = r?.sticking;
  if (!s) return null;
  // Always by raw time: the stored heights are shares of the rep's own travel, which a failed rep never completes.
  const last = c.grid[t.findLastIndex(isNum)] ?? 0;
  const u0 = rawToAxis(c, t, s.start_s);
  if (u0 == null || last < u0) return null;
  return { u0, um: rawToAxis(c, t, s.min_s) ?? last, u1: rawToAxis(c, t, s.end_s) ?? last };
}
