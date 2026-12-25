import { describe, expect, it } from "vitest";
import type { Rep, SetAnalysis } from "@/contracts";
import { edgesBetween, noteAt, noteFor, pitchOf, scoreOf } from "./sound";

const cents = (a: number, b: number) => 1200 * Math.log2(b / a);
const missing = { value: null, unit: "m", confidence: 0, basis: "unavailable" as const, reason: "test" };

/** One rep on a 0.1 s clock: down 0.5 to 1.5 s, up 2 to 4 s with a stall at 3 s. The bar is not seen from 3.5 to 3.7 s. */
function set(metric = true): SetAnalysis {
  const t = Array.from({ length: 51 }, (_, i) => i / 10);
  const speed = (s: number) => (s >= 0.5 && s <= 1.5 ? -0.4 : s >= 2 && s <= 4 ? 0.6 - 0.5 * Math.exp(-(((s - 3) / 0.3) ** 2)) : 0);
  const v = t.map(speed);
  let height = 300;
  const y_px = v.map((x) => (height += x * 10));
  const rep = { index: 1, outcome: "completed", eccentric: { start_s: 0.5, end_s: 1.5 }, concentric: { start_s: 2, end_s: 4 }, sticking_height: missing } as unknown as Rep;
  return {
    reps: [rep],
    trajectory: { t, v_mps: metric ? v : null, v_sigma_mps: null, y_m: null, x_m: null, a_mps2: null, x_px: t, y_px, tracked: t.map((s) => s < 3.45 || s > 3.75) },
  } as unknown as SetAnalysis;
}

describe("speed to pitch", () => {
  it("turns equal steps in speed into equal musical steps, over two octaves", () => {
    const steps = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6].map((v) => pitchOf(v, 0.6));
    const gaps = steps.slice(1).map((hz, i) => cents(steps[i]!, hz));
    gaps.forEach((g) => expect(g).toBeCloseTo(400, 6));
    expect(cents(steps[0]!, steps.at(-1)!)).toBeCloseTo(2400, 6);
  });
  it("is scaled to the set, so the same share of the top speed sounds the same", () => {
    expect(pitchOf(0.3, 0.6)).toBeCloseTo(pitchOf(0.75, 1.5), 9);
  });
  it("stays inside its range for a dropped bar, a bar that slips back and a set without speed", () => {
    expect(pitchOf(9, 0.6)).toBe(pitchOf(0.6, 0.6));
    expect(pitchOf(-1, 0.6)).toBe(pitchOf(0, 0.6));
    expect(pitchOf(1, 0)).toBe(pitchOf(0, 1));
  });
  it("plays the way down lower and softer than the way up", () => {
    for (const v of [0, 0.3, 0.6]) {
      const [up, down] = [noteFor(v, 0.6, "up"), noteFor(v, 0.6, "down")];
      expect(down.hz).toBeLessThan(up.hz);
      expect(down.level).toBeLessThan(0.75 * up.level);
    }
  });
});

describe("the sound of a set", () => {
  const score = scoreOf(set())!;
  it("sinks at the sticking point and rises again", () => {
    const [before, stuck, after] = [2.3, 3, 3.9].map((s) => noteAt(score, s)!.hz);
    expect(cents(stuck!, before!)).toBeGreaterThan(1200);
    expect(cents(stuck!, after!)).toBeGreaterThan(1200);
  });
  it("is silent between reps, at the bottom, and where the bar was not seen", () => {
    for (const s of [0.2, 1.75, 3.6, 4.6]) expect(noteAt(score, s)).toBeNull();
    expect(noteAt(score, 1)!.way).toBe("down");
    expect(noteAt(score, 3.3)!.way).toBe("up");
  });
  it("sounds the same without a scale, but claims no m/s", () => {
    const bare = scoreOf(set(false))!;
    expect(bare.metric).toBe(false);
    for (const s of [2.4, 3]) expect(Math.abs(cents(noteAt(score, s)!.hz, noteAt(bare, s)!.hz))).toBeLessThan(120);
  });
  it("has no sound when there is no rep", () => {
    expect(scoreOf({ ...set(), reps: [] })).toBeNull();
  });
  it("ticks once at each end of a rep, and not when the clock jumps", () => {
    const { reps } = score;
    const heard = Array.from({ length: 300 }, (_, i) => edgesBetween(reps, i / 60, (i + 1) / 60)).flat();
    expect(heard).toEqual(["start", "end"]);
    expect(edgesBetween(reps, 0, 5)).toEqual([]);
    expect(edgesBetween(reps, 4.2, 3.9)).toEqual([]);
  });
});
