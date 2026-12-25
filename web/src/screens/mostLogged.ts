import type { Workout } from "@/contracts";

export interface TopSet { day: string; weight_kg: number | null; reps: number }
export interface LoggedMost { id: string; title: string; sets: TopSet[] }

/** The exercises logged in the most workouts, each with its heaviest working set per workout, oldest first. */
export function mostLogged(workouts: Workout[], limit = 4): LoggedMost[] {
  const byId = new Map<string, LoggedMost>();
  for (const w of [...workouts].sort((a, b) => a.start_time.localeCompare(b.start_time))) {
    for (const e of w.exercises) {
      const top = e.sets
        .filter((s) => s.type !== "warmup" && s.reps)
        .sort((a, b) => (b.weight_kg ?? 0) - (a.weight_kg ?? 0) || b.reps! - a.reps!)[0];
      if (!top) continue;
      const entry = byId.get(e.template_id) ?? { id: e.template_id, title: e.title, sets: [] };
      entry.title = e.title;
      entry.sets.push({ day: w.start_time, weight_kg: top.weight_kg ?? null, reps: top.reps! });
      byId.set(e.template_id, entry);
    }
  }
  return [...byId.values()].sort((a, b) => b.sets.length - a.sets.length).slice(0, limit);
}

export interface LoggedLine { of: "kg" | "reps"; points: { day: string; value: number }[] }

/**
 * What to draw of an exercise: the weight, or the reps where most sessions have no weight. A session without the drawn
 * number is left out. Null when fewer than two are left, because one point shows no course.
 */
export function loggedLine(sets: TopSet[]): LoggedLine | null {
  const weighted = sets.filter((s) => s.weight_kg);
  const heavy = weighted.length * 2 >= sets.length;
  const points = heavy ? weighted.map((s) => ({ day: s.day, value: s.weight_kg! })) : sets.filter((s) => !s.weight_kg).map((s) => ({ day: s.day, value: s.reps }));
  return points.length > 1 ? { of: heavy ? "kg" : "reps", points } : null;
}
