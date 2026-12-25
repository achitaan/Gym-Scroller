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

/** What stands in the weight field. `from` is the key of the logged set it was taken from, null when the lifter typed it. */
export interface BarWeight { kg: number | null; from: string | null }

/** A logged set brings its weight. One without a weight, or none at all, leaves the field as it was. */
export const weightFrom = (link: SetLink | undefined, now: BarWeight): BarWeight => (link?.weightKg == null ? now : { kg: link.weightKg, from: link.key });

/**
 * A weight from the log counts only while its set is chosen. Without the set it would pass for one the lifter typed, and
 * apps that may not see the log are shown those.
 */
export const weightOn = (w: BarWeight, link: SetLink | undefined) => (w.from === null || w.from === link?.key ? w.kg : null);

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
