import { describe, expect, it } from "vitest";
import { chance, percent } from "./words";

describe("chance", () => {
  it("never claims to be certain", () => {
    expect([0, 0.0005, 0.004, 0.006, 0.5, 0.994, 0.996, 1].map(chance)).toEqual(["under 1%", "under 1%", "under 1%", "1%", "50%", "99%", "over 99%", "over 99%"]);
  });
  it("lets a counted share be none or all", () => {
    expect([0, 0.001, 0.25, 0.999, 1].map(percent)).toEqual(["0%", "under 1%", "25%", "over 99%", "100%"]);
  });
});
