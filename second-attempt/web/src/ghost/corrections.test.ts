import { expect, it } from "vitest";
import { addRep, answered, fromCorrections, isLost, markLost, moveMark, setPoint, toCorrections, toEdit, toOverride } from "./corrections";

const rep = { start_s: 1, end_s: 4, eccentric: { start_s: 1, end_s: 2 }, pause: { start_s: 2, end_s: 2.3 }, concentric: { start_s: 2.3, end_s: 4 }, outcome: "failed" as const };
it("round-trips reps, deadlift order included", () => {
  expect(toOverride(toEdit(rep))).toEqual(rep);
  const dl = { start_s: 0, end_s: 3, concentric: { start_s: 0, end_s: 1.5 }, eccentric: { start_s: 1.5, end_s: 3 }, pause: null, outcome: "completed" as const };
  expect(toOverride(toEdit(dl))).toEqual(dl);
});
it("keeps marks in order and reps apart", () => {
  const two = [toEdit(rep), { ...toEdit(rep), marks: [5, 6, 6.3, 8] }];
  expect(moveMark(two, 0, 1, 9, 10)[0]!.marks[1]).toBeCloseTo(2.25);
  expect(moveMark(two, 0, 3, 9, 10)[0]!.marks[3]).toBe(5);
  expect(addRep(two, 4.5, 10, "squat")).toHaveLength(3);
  expect(addRep(two, 2, 10, "squat")).toBeNull();
});
it("lets a click and a not-visible mark replace each other", () => {
  let d = markLost(fromCorrections(undefined, 0.45), 5, 9);
  d = markLost(d, 10, 12);
  expect(d.lost).toEqual([[5, 12]]);
  d = setPoint(d, { i: 7, x: 1, y: 2 });
  expect(isLost(d, 7)).toBe(false); expect(d.lost).toEqual([[5, 6], [8, 12]]);
  expect(answered(d, { start_i: 7, end_i: 7, suggested_i: 7, reason: "lost" })).toBe(true);
  expect(markLost(d, 7, 7).points).toEqual([]);
});
it("sends a quad only when it is complete", () => {
  const d = { ...fromCorrections(undefined, null), quad: [[0, 0], [1, 0], [1, 1]] as [number, number][], quadSize: [1, 1] as [number, number] };
  expect(toCorrections(d).quad).toBeNull();
  expect(toCorrections({ ...d, quad: [...d.quad, [0, 1]] }).quad_size_m).toEqual([1, 1]);
});
