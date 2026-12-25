import type { Routine, RoutineExercise, RoutineSet } from "@/contracts";

export type DiffLine = { kind: "same" | "added" | "removed"; text: string };
export interface DiffBlock { title: string; status: "added" | "removed" | "changed"; lines: DiffLine[] }

export function setText(s: RoutineSet, weight: (kg: number) => string): string {
  const reps = s.rep_range_start != null && s.rep_range_end != null ? `${s.rep_range_start} to ${s.rep_range_end} reps` : s.reps != null ? `${s.reps} ${s.reps === 1 ? "rep" : "reps"}` : null;
  const parts = [
    s.weight_kg != null ? weight(s.weight_kg) : null, reps,
    s.duration_s != null ? `${s.duration_s} s` : null, s.distance_m != null ? `${s.distance_m} m` : null,
  ].filter(Boolean).join(" × ");
  const type = s.type && s.type !== "normal" ? ` (${s.type === "warmup" ? "warm-up" : s.type === "dropset" ? "drop set" : "to failure"})` : "";
  return (parts || "Open set") + type;
}

/** Longest common subsequence, so inserting one set does not mark every later set as changed. */
function lines(a: string[], b: string[]): DiffLine[] {
  const L = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) L[i]![j] = a[i] === b[j] ? L[i + 1]![j + 1]! + 1 : Math.max(L[i + 1]![j]!, L[i]![j + 1]!);
  const out: DiffLine[] = [];
  let i = 0, j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { out.push({ kind: "same", text: a[i]! }); i++; j++; }
    else if (i < a.length && (j >= b.length || L[i + 1]![j]! >= L[i]![j + 1]!)) out.push({ kind: "removed", text: a[i++]! });
    else out.push({ kind: "added", text: b[j++]! });
  }
  return out;
}

const describe = (e: RoutineExercise, weight: (kg: number) => string) => [
  ...(e.notes ? [`Note: ${e.notes}`] : []),
  ...(e.rest_s != null ? [`Rest ${e.rest_s} s`] : []),
  ...e.sets.map((s) => setText(s, weight)),
];

/** What Apply would change, exercise by exercise. Untouched exercises are only counted. */
/** The routine to start with: what the user picked, else the first that trains the lift. Never one that has the change. */
export function routineFor(routines: Routine[], has: ReadonlySet<string>, trains: ReadonlySet<string>, picked: string | null): string | null {
  const open = routines.filter((r) => !has.has(r.id));
  return (open.find((r) => r.id === picked) ?? open.find((r) => r.exercises.some((e) => trains.has(e.template_id))))?.id ?? null;
}

export function diffRoutine(before: Routine, after: Routine, weight: (kg: number) => string): { blocks: DiffBlock[]; unchanged: number } {
  const left = before.exercises.map((e) => ({ e, used: false }));
  const blocks: DiffBlock[] = [];
  let unchanged = 0;
  for (const e of after.exercises) {
    const match = left.find((l) => !l.used && l.e.template_id === e.template_id);
    if (!match) { blocks.push({ title: e.title, status: "added", lines: describe(e, weight).map((text) => ({ kind: "added", text })) }); continue; }
    match.used = true;
    const d = lines(describe(match.e, weight), describe(e, weight));
    if (d.every((l) => l.kind === "same")) unchanged++;
    else blocks.push({ title: e.title, status: "changed", lines: d });
  }
  for (const l of left) if (!l.used) blocks.push({ title: l.e.title, status: "removed", lines: describe(l.e, weight).map((text) => ({ kind: "removed", text })) });
  return { blocks, unchanged };
}
