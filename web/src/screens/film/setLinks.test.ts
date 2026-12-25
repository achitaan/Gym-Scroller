import { describe, expect, it } from "vitest";
import type { ExerciseTemplate, Workout } from "@/contracts";
import { setLinks, weightFrom, weightOn } from "./setLinks";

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

describe("the weight on the bar", () => {
  const [a, b] = setLinks([workout("new", "2026-02-01T00:00:00Z"), workout("old", "2026-01-01T00:00:00Z")], templates, "squat");
  const typed = { kg: 150, from: null };
  it("comes from the chosen set, and goes with it", () => {
    const taken = weightFrom(a, { kg: null, from: null });
    expect(weightOn(taken, a)).toBe(180);
    expect(weightOn(taken, undefined)).toBeNull();                              // "Not logged yet", or another lift
    expect(weightOn(weightFrom({ ...b!, weightKg: null }, taken), b)).toBeNull();   // a set without a weight does not get that of another
  });
  it("stays when the lifter typed it", () => {
    expect(weightOn(typed, undefined)).toBe(150);
    expect(weightOn(weightFrom({ ...a!, weightKg: null }, typed), a)).toBe(150);
    expect(weightOn(weightFrom(undefined, typed), undefined)).toBe(150);
  });
});
