import { describe, expect, it } from "vitest";
import type { Measure, Rep, SetAnalysis, Trajectory } from "@/contracts";
import { ghostTime, indexAt, parseColor, platesPerSide, referenceInClip, repAt, repSpan, runs, sampleAt, speedMix, stickingTime, tickDigits, ticks, timeShareAtHeight, topSpeed } from "./math";
import { Playhead } from "./playhead";

const m = (value: number | null, unit = "%"): Measure => ({ value, unit });
const rep = (over: Partial<Rep>): Rep => ({
  index: 1, eccentric: null, concentric: { start_s: 0, end_s: 1 }, outcome: "completed", outcome_confidence: 1,
  mean_velocity: m(0.5, "m/s"), peak_velocity: m(0.5, "m/s"), rom: m(0.5, "m"), eccentric_duration: m(1, "s"), concentric_duration: m(1, "s"),
  pause_duration: m(0, "s"), sticking_velocity: m(0.1, "m/s"), sticking_height: m(40), path_deviation: m(0.01, "m"), depth: m(null, "m"), ...over,
});
/** Bar climbs 1 m in 1 s at constant speed, 11 samples. */
const t = Array.from({ length: 11 }, (_, i) => i / 10);
const traj: Trajectory = { t, x_m: t.map(() => 0), y_m: t, v_mps: t.map(() => 1), v_sigma_mps: null, a_mps2: null, x_px: t, y_px: t, tracked: t.map(() => true) };

describe("sampling", () => {
  it("finds the nearest sample and clamps outside the clock", () => {
    expect(indexAt([0, 1, 2], 1.4)).toBe(1);
    expect(indexAt([0, 1, 2], 1.6)).toBe(2);
    expect(indexAt([0, 1, 2], -5)).toBe(0);
    expect(indexAt([], 1)).toBe(-1);
  });
  it("interpolates between samples, on either side of the nearest one", () => {
    expect(sampleAt([0, 1, 2], [0, 10, 30], 0.25)).toBeCloseTo(2.5);
    expect(sampleAt([0, 1, 2], [0, 10, 30], 1.75)).toBeCloseTo(25);
    expect(sampleAt([0, 1, 2], [0, 10, 30], 9)).toBe(30);
    expect(sampleAt([], [], 1)).toBeNull();
  });
  it("splits tracked samples from gaps", () => {
    const seen = [true, true, false, false, true];
    expect(runs(seen)).toEqual([{ from: 0, to: 1 }, { from: 4, to: 4 }]);
    expect(runs(seen, false)).toEqual([{ from: 2, to: 3 }]);
  });
});

describe("axis", () => {
  it("uses round steps and prints them without collisions", () => {
    expect(ticks(-0.6, 0.8, 4)).toEqual([-0.5, 0, 0.5]);
    expect(ticks(0, 0.8, 4)).toEqual([0, 0.2, 0.4, 0.6, 0.8]);
    expect(tickDigits([0, 0.25, 0.5])).toBe(2);
    expect(tickDigits([0, 20, 40])).toBe(0);
  });
});

describe("sticking point", () => {
  it("reads the time back off the path", () => {
    expect(stickingTime(traj, rep({}))).toBeCloseTo(0.4);
  });
  it("is where the bar stopped when the rep failed", () => {
    expect(stickingTime(traj, rep({ outcome: "failed", concentric: { start_s: 0, end_s: 0.7 } }))).toBe(0.7);
  });
  it("is absent when the server measured none", () => {
    expect(stickingTime(traj, rep({ sticking_height: m(null) }))).toBeNull();
  });
  it("scales heights of a failed rep by the part of the range it covered", () => {
    // Climbed 100 % of its own path, which was 40 % of a full rep: 20 % of a full rep is halfway through.
    expect(timeShareAtHeight(traj, rep({ outcome: "failed" }), 20)).toBeCloseTo(50);
    expect(timeShareAtHeight(traj, rep({ outcome: "failed" }), 60)).toBeNull();
    expect(timeShareAtHeight(traj, rep({}), 20)).toBeCloseTo(20);
  });
});

describe("rep span", () => {
  it("covers the lowering whether it comes before or after the ascent", () => {
    const squat = rep({ eccentric: { start_s: 1, end_s: 2 }, concentric: { start_s: 2, end_s: 3 } });
    const pull = rep({ concentric: { start_s: 1, end_s: 2 }, eccentric: { start_s: 2.5, end_s: 4 } });
    expect(repSpan(squat)).toEqual({ start: 1, end: 3 });
    expect(repSpan(pull)).toEqual({ start: 1, end: 4 });
    expect(repAt([pull], 3)).toBe(pull);
    expect(repAt([pull], 0.5)).toBeNull();
  });
});

describe("ghost", () => {
  const subject = rep({ index: 2, concentric: { start_s: 10, end_s: 13 } });
  const best = rep({ index: 1, concentric: { start_s: 2, end_s: 3 } });
  it("runs from the same start and waits at its own finish", () => {
    expect(ghostTime(10.5, subject, best)).toBeCloseTo(2.5);
    expect(ghostTime(12.5, subject, best)).toBe(3);
    expect(ghostTime(9.9, subject, best)).toBeNull();
  });
  it("is not drawn from this clip when the reference came from an earlier one", () => {
    const comparison = { reference_rep: 1, subject_rep: 2 };
    expect(referenceInClip({ reps: [best, subject], comparison } as unknown as SetAnalysis)?.index).toBe(1);
    expect(referenceInClip({ reps: [{ ...best, outcome: "failed" }, subject], comparison } as unknown as SetAnalysis)).toBeNull();
    expect(referenceInClip({ reps: [subject], comparison: null } as unknown as SetAnalysis)).toBeNull();
  });
});

describe("encodings", () => {
  it("maps speed onto the ramp and clamps", () => {
    expect(speedMix(0, 1, [200, 0, 0], [0, 0, 0])).toEqual([200, 0, 0]);
    expect(speedMix(-1, 1, [200, 0, 0], [0, 0, 0])).toEqual([200, 0, 0]);
    expect(speedMix(0.5, 1, [200, 0, 0], [0, 100, 0])).toEqual([100, 50, 0]);
    expect(topSpeed({ ...traj, v_mps: null }, [rep({})])).toBeNull();
  });
  it("reads CSS colours", () => {
    expect(parseColor(" #fff ")).toEqual([255, 255, 255]);
    expect(parseColor("rgb(1 2 3 / 0.5)")).toEqual([1, 2, 3]);
  });
  it("loads a 20 kg bar the way a loader would", () => {
    expect(platesPerSide(182.5)).toEqual([25, 25, 25, 5, 1.25]);
    expect(platesPerSide(60)).toEqual([20]);
    expect(platesPerSide(20)).toEqual([]);
    expect(platesPerSide(15)).toEqual([]);
  });
});

describe("Playhead", () => {
  it("clamps, and only tells listeners about real moves", () => {
    const head = new Playhead(1, 5);
    const seen: number[] = [];
    const off = head.subscribe((x) => seen.push(x));
    head.set(3);
    head.set(3);
    head.set(99);
    off();
    head.set(2);
    expect(seen).toEqual([3, 5]);
  });
});
