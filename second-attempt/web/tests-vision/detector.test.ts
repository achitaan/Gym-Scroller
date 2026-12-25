import { describe, expect, it } from "vitest";
import { DETECTOR_SIZE, bestPlate, detectorInput } from "@/vision/detector";

const logit = (p: number) => Math.log(p / (1 - p));

describe("plate detector input and output", () => {
  it("normalises each channel with the published ImageNet statistics", () => {
    const rgba = new Uint8ClampedArray(8 * 4 * 4);
    for (let i = 0; i < rgba.length; i += 4) rgba.set([255, 0, 51, 255], i);
    const t = detectorInput(rgba, 8, 4), plane = DETECTOR_SIZE ** 2;
    expect(t[100]).toBeCloseTo((1 - 0.485) / 0.229, 4);
    expect(t[plane + 100]).toBeCloseTo(-0.456 / 0.224, 4);
    expect(t[2 * plane + 100]).toBeCloseTo((0.2 - 0.406) / 0.225, 4);
  });

  it("takes the most confident plate and undoes the squash to a square", () => {
    const boxes = new Float32Array([0.1, 0.1, 0.1, 0.2, 0.5, 0.25, 0.1, 0.2, 0.9, 0.9, 0.01, 0.2]);
    const found = bestPlate(boxes, new Float32Array([logit(0.6), 0, logit(0.9), 0, logit(0.99), 0]), 2, 800, 400)!;
    expect(found.x).toBeCloseTo(399.5, 3);
    expect(found.y).toBeCloseTo(99.5, 3);
    expect(found.radius).toBeCloseTo(40, 3);
    expect(found.score).toBeCloseTo(0.9, 4);
  });

  it("returns null when nothing is confident", () => {
    expect(bestPlate(new Float32Array([0.5, 0.5, 0.1, 0.1]), new Float32Array([logit(0.4), 0]), 2, 800, 400)).toBeNull();
  });
});
