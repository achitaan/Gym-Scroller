import { describe, expect, it } from "vitest";
import { axisToRaw, rawToAxis, seekIndex, stickingOnAxis, valueAt } from "./axis";
import { bandColor } from "./color";
import { extent, linear, linePath, locate, ribbonPath, runs, sampleAt, ticks } from "./scale";
import { deltaWords, exceeds, noiseWords, showMeasure, shownUnit, zBin } from "./words";
import type { Curve, GhostRep } from "../contracts.gen";

describe("scales", () => {
  it("round-trips", () => {
    const s = linear([-1, 3], [40, 440]);
    expect(s(0)).toBe(140);
    expect(s.invert(s(1.7))).toBeCloseTo(1.7);
  });
  it("ticks are round and inside", () => {
    expect(ticks(-0.02, 0.61, 4)).toEqual([0, 0.2, 0.4, 0.6]);
    expect(ticks(1, 1)).toEqual([1]);
  });
  it("extent ignores nulls", () => expect(extent([[null, 1, 3]], 0)).toEqual([1, 3]));
});

describe("gaps", () => {
  const id = (v: number) => v;
  it("splits at null and never bridges", () => {
    expect(runs(6, [1, 2, null, 4, 5, null])).toEqual([[0, 1], [3, 4]]);
    const d = linePath([0, 1, 2, 3, 4], [1, 1, null, 1, 1], id, id);
    expect(d.match(/M/g)).toHaveLength(2);
    expect(d).not.toContain("L2.0");
    expect(ribbonPath([0, 1, 2, 3], [0, 0, null, 0], [1, 1, 1, 1], id, id).match(/M/g)).toHaveLength(1);
  });
  it("sampleAt returns null inside a gap and outside", () => {
    expect(sampleAt([0, 1, 2], [0, 10, null], 0.5)).toBe(5);
    expect(sampleAt([0, 1, 2], [0, 10, null], 1.5)).toBeNull();
    expect(sampleAt([0, 1], [0, 10], 3)).toBeNull();
  });
});

describe("seek mapping", () => {
  const time = { axis: "time_s" as const, grid: [-1, 0, 1, 2] };
  const t = [4, null, 6, 7];
  it("time axis is exact even inside a gap", () => {
    expect(axisToRaw(time, t, 0.25)).toBeCloseTo(5.25);
    expect(rawToAxis(time, t, 5.25)).toBeCloseTo(0.25);
    expect(rawToAxis(time, t, 9)).toBeNull();
  });
  const height = { axis: "height" as const, grid: [0, 0.25, 0.5, 0.75, 1] };
  const h = [3, 3.4, 3.9, null, null];
  it("height axis interpolates raw time; beyond a failed rep it lands on the last height reached", () => {
    expect(axisToRaw(height, h, 0.375)).toBeCloseTo(3.65);
    expect(axisToRaw(height, h, 0.95)).toBe(3.9);
    expect(rawToAxis(height, h, 3.65)).toBeCloseTo(0.375);
    expect(rawToAxis(height, h, 5)).toBeNull();
  });
  it("phase axis works when the eccentric happens after the concentric", () => {
    const phase = { axis: "phase" as const, grid: [0, 0.5, 1, 2, 2.5, 3] };
    const raw = [8, 9, 10, 2, 3, 4];
    expect(rawToAxis(phase, raw, 3.5)).toBeCloseTo(2.75);
    expect(rawToAxis(phase, raw, 8.5)).toBeCloseTo(0.25);
    expect(axisToRaw(phase, raw, 2.75)).toBeCloseTo(3.5);
    expect(locate(raw, 6)).toBeNull();
  });
  it("a click on the reference seeks the subject at the same grid index", () => {
    expect(seekIndex(height, { t: h } as unknown as Curve, 2)).toBe(3.9);
  });
  it("valueAt is null beside a gap", () => {
    expect(valueAt([0, 1, 2], [0, 4, null], 0.5)).toBe(2);
    expect(valueAt([0, 1, 2], [0, 4, null], 1.5)).toBeNull();
    expect(valueAt([0, 1, 2], [0, 4, 6], 2)).toBe(6);
  });
  it("sticking region is placed by raw time and ends where the rep stopped", () => {
    const r = { sticking: { start_s: 3, min_s: 3.4, end_s: 3.9, start_height: 0.2, min_height: 0.4, end_height: 0.6 } } as unknown as GhostRep;
    expect(stickingOnAxis(height, h, r)).toEqual({ u0: 0, um: 0.25, u1: 0.5 });
    const late = { sticking: { ...r.sticking!, end_s: 4.4 } } as unknown as GhostRep;
    expect(stickingOnAxis(height, h, late)?.u1).toBe(0.5);
    expect(stickingOnAxis({ axis: "time_s", grid: [0, 1] }, [3, 4], r)?.um).toBeCloseTo(0.4);
    expect(stickingOnAxis(height, h, undefined)).toBeNull();
  });
});

describe("words", () => {
  it("states uncalibrated units", () => {
    expect(shownUnit("plate", "speed", "metric").unit).toBe("plates/s");
    expect(shownUnit("m", "length", "imperial").unit).toBe("in");
    expect(deltaWords("velocity", -0.12, "m", "metric")).toBe("0.12\u00a0m/s slower");
    expect(deltaWords("elapsed", 0.3, "px", "metric")).toBe("0.30\u00a0s later");
  });
  it("noise wording and bins", () => {
    expect(noiseWords(-3.1)).toBe("about 3x the measurement noise");
    expect(noiseWords(1)).toBe("within measurement noise");
    expect(noiseWords(1.4, -0.06, 0.02)).toBe("too small to flag");
    expect([zBin(-4, -1), zBin(4, 1), zBin(1.9, 1), zBin(null, 1)]).toEqual([-2, -2, 0, null]);
  });
  it("needs a sigma to claim a clear difference", () => {
    expect(exceeds({ value: 1, unit: "s" })).toBeNull();
    expect(exceeds({ value: -1, unit: "s", sigma: 0.4 })).toBe(true);
  });
  it("formats through the host", () => {
    expect(showMeasure({ value: -0.031, sigma: 0.01, unit: "m" }, "metric")).toEqual({ value: "\u22123.1", sigma: "1.0", unit: "cm" });
    expect(showMeasure({ value: 0.5, unit: "plate/s" }, "metric")?.unit).toBe("plates/s");
    expect(showMeasure({ value: null, unit: "m", reason: "x" }, "metric")).toBeNull();
  });
  it("speed ramp is clamped and theme aware", () => {
    expect(bandColor(-9, 0, 1, "light")).toBe(bandColor(0, 0, 1, "light"));
    expect(bandColor(0, 0, 1, "light")).not.toBe(bandColor(0, 0, 1, "dark"));
  });
});
