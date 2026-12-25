import type { Corrections, GhostRep, Lift, PhaseSpan, RepOutcome, RepOverride, ReviewSpan } from "./contracts.gen";

/** Pure model behind the correction editor. */
export type PhaseName = "eccentric" | "pause" | "concentric";
/** n phases that touch each other, so n + 1 marks. */
export interface EditRep { phases: PhaseName[]; marks: number[]; outcome: RepOutcome }
export interface Draft {
  points: { i: number; x: number; y: number; radius?: number | null }[];
  lost: [number, number][];
  plate: number | null;
  quad: [number, number][];
  quadSize: [number | null, number | null];
  /** null = leave rep detection alone */
  reps: EditRep[] | null;
}

type AnyRep = Pick<GhostRep, "start_s" | "end_s" | "concentric"> & { eccentric?: PhaseSpan | null; pause?: PhaseSpan | null; outcome?: RepOutcome };
export function toEdit(r: AnyRep): EditRep {
  const s = (["eccentric", "pause", "concentric"] as const).flatMap((name) => {
    const p = r[name];
    return p && (name === "concentric" || p.end_s > p.start_s) ? [{ name, a: p.start_s, b: p.end_s }] : [];
  }).sort((p, q) => p.a - q.a);
  return {
    phases: s.map((p) => p.name), outcome: r.outcome ?? "completed",
    marks: [Math.min(r.start_s, s[0]!.a), ...s.slice(1).map((p) => p.a), Math.max(r.end_s, s[s.length - 1]!.b)],
  };
}
export function toOverride(r: EditRep): RepOverride {
  const get = (n: PhaseName): PhaseSpan | null => { const k = r.phases.indexOf(n); return k < 0 ? null : { start_s: r.marks[k]!, end_s: r.marks[k + 1]! }; };
  return { start_s: r.marks[0]!, end_s: r.marks[r.marks.length - 1]!, eccentric: get("eccentric"), pause: get("pause"), concentric: get("concentric")!, outcome: r.outcome };
}
export const MIN_PHASE = 0.05;
/** Move one mark, stopped by its neighbours and by the reps on either side. */
export function moveMark(reps: EditRep[], rep: number, mark: number, t: number, end: number): EditRep[] {
  const m = reps[rep]!.marks;
  const lo = mark > 0 ? m[mark - 1]! + MIN_PHASE : rep > 0 ? reps[rep - 1]!.marks.at(-1)! : 0;
  const hi = mark < m.length - 1 ? m[mark + 1]! - MIN_PHASE : reps[rep + 1]?.marks[0] ?? end;
  const to = Math.max(lo, Math.min(hi, t));
  return reps.map((r, k) => (k === rep ? { ...r, marks: r.marks.map((x, j) => (j === mark ? to : x)) } : r));
}
/** A new rep around t, in the free room there. Null when there is none. */
export function addRep(reps: EditRep[], t: number, end: number, lift: Lift): EditRep[] | null {
  const lo = Math.max(0, ...reps.map((r) => r.marks.at(-1)!).filter((x) => x <= t)), hi = Math.min(end, ...reps.map((r) => r.marks[0]!).filter((x) => x >= t));
  if (reps.some((r) => r.marks[0]! < t && r.marks.at(-1)! > t) || hi - lo < 0.4) return null;
  const a = Math.max(lo, t - 1.2), b = Math.min(hi, a + 2.4);
  const rep: EditRep = { phases: lift === "deadlift" ? ["concentric", "eccentric"] : ["eccentric", "concentric"], marks: [a, (a + b) / 2, b], outcome: "completed" };
  return [...reps, rep].sort((p, q) => p.marks[0]! - q.marks[0]!);
}

export const fromCorrections = (c: Corrections | undefined, plate: number | null): Draft => ({
  points: [...(c?.points ?? [])], lost: (c?.lost_spans ?? []) as unknown as [number, number][],
  plate: c?.plate_diameter_m ?? plate, quad: (c?.quad ?? []) as unknown as [number, number][],
  quadSize: (c?.quad_size_m ?? [null, null]) as unknown as [number | null, number | null], reps: c?.reps?.map(toEdit) ?? null,
});
export function toCorrections(d: Draft): Corrections {
  const [w, h] = d.quadSize, quad = d.quad.length === 4 && !!w && !!h;
  return {
    points: d.points, lost_spans: d.lost, plate_diameter_m: d.plate, reps: d.reps?.map(toOverride) ?? null,
    quad: quad ? (d.quad as unknown as Corrections["quad"]) : null, quad_size_m: quad ? [w, h] : null,
  };
}
export const setPoint = (d: Draft, p: Draft["points"][number]): Draft => ({
  ...d, points: [...d.points.filter((q) => q.i !== p.i), p].sort((a, b) => a.i - b.i), lost: d.lost.flatMap((s) => without(s, p.i)),
});
const without = ([a, b]: [number, number], i: number): [number, number][] =>
  (i < a || i > b ? [[a, b]] : ([[a, i - 1], [i + 1, b]] as [number, number][]).filter(([x, y]) => y >= x));
export function markLost(d: Draft, a: number, b: number): Draft {
  let lo = a, hi = b;
  const rest = d.lost.filter(([x, y]) => { if (y < lo - 1 || x > hi + 1) return true; lo = Math.min(lo, x); hi = Math.max(hi, y); return false; });
  return { ...d, lost: [...rest, [lo, hi] as [number, number]].sort((p, q) => p[0] - q[0]), points: d.points.filter((p) => p.i < a || p.i > b) };
}
export const isLost = (d: Draft, i: number) => d.lost.some(([a, b]) => i >= a && i <= b);
export const answered = (d: Draft, s: ReviewSpan) => (s.reason === "boundary" ? d.reps != null
  : d.points.some((p) => p.i >= s.start_i && p.i <= s.end_i) || d.lost.some(([a, b]) => a <= s.end_i && b >= s.start_i));
