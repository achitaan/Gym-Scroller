import type { ExerciseTemplate, Lift, Workout } from "@/contracts";

export interface SetLink {
  key: string;
  workoutId: string;
  workoutTitle: string;
  day: string;
  exerciseIndex: number;
  setIndex: number;
  exerciseTitle: string;
  setNumber: number;
  weightKg: number | null;
  reps: number | null;
}

/** Working sets of one lift, newest workout first, that a clip can be attached to. */
export function setLinks(workouts: Workout[], templates: ExerciseTemplate[], lift: Lift, limit = 40): SetLink[] {
  const ids = new Set(templates.filter((t) => t.lift === lift).map((t) => t.id));
  const out: SetLink[] = [];
  for (const w of [...workouts].sort((a, b) => b.start_time.localeCompare(a.start_time))) {
    for (const ex of w.exercises) {
      if (!ids.has(ex.template_id)) continue;
      ex.sets.forEach((s, i) => {
        if (s.type === "warmup") return;
        out.push({
          key: `${w.id}/${ex.index}/${s.index}`, workoutId: w.id, workoutTitle: w.title, day: w.start_time, exerciseIndex: ex.index, setIndex: s.index,
          exerciseTitle: ex.title, setNumber: i + 1, weightKg: s.weight_kg ?? null, reps: s.reps ?? null,
        });
      });
    }
  }
  return out.slice(0, limit);
}
