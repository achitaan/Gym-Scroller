import { expect, test } from "vitest";
import type { Workout } from "@/contracts";
import { mostLogged } from "./mostLogged";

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
