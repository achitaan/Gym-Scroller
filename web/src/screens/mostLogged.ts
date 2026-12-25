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
