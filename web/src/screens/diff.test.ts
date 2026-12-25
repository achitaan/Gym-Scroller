import { describe, expect, it } from "vitest";
import type { Routine, RoutineSet } from "@/contracts";
import { diffRoutine, routineFor } from "./diff";

const kg = (n: number) => `${n} kg`;
const set = (weight_kg: number, reps: number): RoutineSet => ({ type: "normal", weight_kg, reps });
const routine = (...exercises: [string, RoutineSet[]][]): Routine => ({
  id: "r", title: "Day", exercises: exercises.map(([title, sets]) => ({ template_id: title, title, sets })),
});

describe("diffRoutine", () => {
  it("marks only an inserted set, not the sets after it", () => {
    const d = diffRoutine(routine(["Squat", [set(100, 5), set(120, 3)]]), routine(["Squat", [set(100, 5), set(110, 4), set(120, 3)]]), kg);
    expect(d.blocks).toEqual([{ title: "Squat", status: "changed", lines: [
      { kind: "same", text: "100 kg × 5 reps" }, { kind: "added", text: "110 kg × 4 reps" }, { kind: "same", text: "120 kg × 3 reps" },
    ] }]);
  });
  it("counts untouched exercises and reports added and removed ones", () => {
    const d = diffRoutine(routine(["Squat", [set(100, 5)]], ["Row", [set(60, 8)]]), routine(["Squat", [set(100, 5)]], ["Pause squat", [set(80, 3)]]), kg);
    expect(d.unchanged).toBe(1);
    expect(d.blocks.map((b) => [b.title, b.status])).toEqual([["Pause squat", "added"], ["Row", "removed"]]);
  });
  it("keeps two entries of the same exercise apart", () => {
    const d = diffRoutine(routine(["Squat", [set(100, 5)]], ["Squat", [set(80, 8)]]), routine(["Squat", [set(100, 5)]], ["Squat", [set(85, 8)]]), kg);
    expect(d.unchanged).toBe(1);
    expect(d.blocks).toHaveLength(1);
  });
});

describe("routineFor", () => {
  const days = [{ ...routine(["Bench", []]), id: "bench" }, { ...routine(["Squat", []]), id: "heavy" }, { ...routine(["Squat", []]), id: "light" }];
  const pick = (has: string[], picked: string | null = null) => routineFor(days, new Set(has), new Set(["Squat"]), picked);
  it("starts with the first routine that trains the lift and does not have the change", () => {
    expect(pick([])).toBe("heavy");
    expect(pick(["heavy"])).toBe("light");
    expect(pick(["heavy", "light"])).toBeNull();
  });
  it("keeps the user's pick, unless that routine got the change in the meantime", () => {
    expect(pick([], "bench")).toBe("bench");
    expect(pick(["bench"], "bench")).toBe("heavy");
  });
});
