import { describe, expect, it } from "vitest";
import { platesPerSide } from "./Plates";
import { formatMeasure } from "./units";

describe("platesPerSide", () => {
  it("loads greedily in competition plates, collars counted", () => {
    expect(platesPerSide(200, true)).toEqual([25, 25, 25, 10, 2.5]); // 20 bar + 5 collars + 2 × 87.5
    expect(platesPerSide(100, false)).toEqual([25, 15]);
    expect(platesPerSide(20, false)).toEqual([]);
  });
  it("draws nothing for less than an empty bar", () => {
    expect(platesPerSide(20, true)).toBeNull();
  });
});

describe("formatMeasure", () => {
  it("converts value and uncertainty together", () => {
    expect(formatMeasure({ value: 100, sigma: 5, unit: "kg" }, "imperial")).toEqual({ value: "220", sigma: "11", unit: "lb" });
    expect(formatMeasure({ value: 0.512, sigma: 0.02, unit: "m" }, "metric")).toEqual({ value: "51.2", sigma: "2.0", unit: "cm" });
  });
  it("never invents a number for a missing measure", () => {
    expect(formatMeasure({ value: null, unit: "kg", reason: "No sets." }, "metric")).toBeNull();
  });
});
