import { expect, test } from "vitest";
import type { Workout } from "@/contracts";
import { loggedLine, mostLogged } from "./mostLogged";

const day = (n: number, exercises: [string, [number | null, number | null, string?][]][]): Workout => ({
  id: `w${n}`, title: "", start_time: `2026-01-0${n}T10:00:00Z`,
  exercises: exercises.map(([id, sets], index) => ({
    index, template_id: id, title: id, sets: sets.map(([weight_kg, reps, type = "normal"], i) => ({ index: i, type: type as "normal", weight_kg, reps })),
  })),
});

test("orders by sessions and keeps the heaviest working set of each, oldest first", () => {
  const log = [
    day(3, [["press", [[80, 10], [85, 8], [120, 1, "warmup"]]]]),
    day(1, [["press", [[70, 10], [70, 12]]], ["fly", [[20, 15]]]]),
    day(2, [["pull up", [[null, 6], [null, 9]]], ["plank", [[null, null]]]]),
  ];
  const [press, ...others] = mostLogged(log);
  expect(press!.id).toBe("press");
  expect(press!.sets.map((s) => [s.weight_kg, s.reps])).toEqual([[70, 12], [85, 8]]);
  expect(others.map((e) => e.id).sort()).toEqual(["fly", "pull up"]);
  expect(others.find((e) => e.id === "pull up")!.sets[0]!.reps).toBe(9);
});

test("an empty log has no exercises", () => expect(mostLogged([])).toEqual([]));

const top = (d: number, weight_kg: number | null, reps: number) => ({ day: `2026-01-0${d}T10:00:00Z`, weight_kg, reps });
test("draws the logged weight, and leaves out a session without one", () => {
  const line = loggedLine([top(1, 60, 10), top(2, null, 12), top(3, 65, 8)])!;
  expect(line.of).toBe("kg");
  expect(line.points.map((p) => p.value)).toEqual([60, 65]);
});

test("draws the reps of an exercise that is mostly done without a weight", () => {
  const line = loggedLine([top(1, null, 6), top(2, 0, 9), top(3, 10, 5)])!;
  expect(line.of).toBe("reps");
  expect(line.points.map((p) => p.value)).toEqual([6, 9]);
});

test("draws nothing from a single session", () => {
  expect(loggedLine([top(1, 60, 10)])).toBeNull();
  expect(loggedLine([top(1, 60, 10), top(2, null, 12)])).toBeNull();
  expect(loggedLine([])).toBeNull();
});
