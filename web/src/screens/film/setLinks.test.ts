import { expect, it } from "vitest";
import type { ExerciseTemplate, Workout } from "@/contracts";
import { setLinks } from "./setLinks";

const templates = [{ id: "sq", lift: "squat" }, { id: "bp", lift: "bench" }] as ExerciseTemplate[];
const workout = (id: string, day: string): Workout => ({
  id, title: id, start_time: day,
  exercises: [
    { index: 0, template_id: "bp", title: "Bench", sets: [{ index: 0, type: "normal", weight_kg: 90, reps: 5 }] },
    { index: 1, template_id: "sq", title: "Squat", sets: [{ index: 0, type: "warmup", weight_kg: 60, reps: 5 }, { index: 1, type: "normal", weight_kg: 180, reps: 2 }] },
  ],
});

it("offers working sets of the chosen lift, newest first, numbered as in the log", () => {
  const links = setLinks([workout("old", "2026-01-01T00:00:00Z"), workout("new", "2026-02-01T00:00:00Z")], templates, "squat");
  expect(links.map((l) => [l.workoutId, l.exerciseIndex, l.setIndex, l.setNumber, l.weightKg])).toEqual([["new", 1, 1, 2, 180], ["old", 1, 1, 2, 180]]);
});
