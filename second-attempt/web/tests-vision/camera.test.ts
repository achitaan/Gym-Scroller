import { describe, expect, it } from "vitest";
import type { TrackedFrame } from "@/contracts";
import { BarTracker, type Shift, steady } from "@/vision/bar";
import { render, shaken } from "./synthetic";

const W = 450, H = 400, FPS = 30;
const barAt = (i: number) => ({ x: 225, y: 230 - 70 * Math.sin(i / 14), r: 40 });
const shakeAt = (i: number) => ({ x: 7 * Math.sin(i / 5), y: 9 * Math.sin(i / 7) });

function follow(n: number, draw: (i: number) => ReturnType<typeof render>) {
  const tracker = new BarTracker(draw(0), { x: 225, y: 230, radius: 40 }, 0);
  return Array.from({ length: n - 1 }, (_, k) => tracker.update(draw(k + 1), (k + 1) / FPS));
}

describe("camera movement", () => {
  it("is measured from the background while the bar moves", () => {
    const seen = follow(40, (i) => shaken({ w: W, h: H, plate: barAt(i), noiseSeed: i + 1 }, shakeAt(i).x, shakeAt(i).y));
    seen.forEach((o, k) => {
      const want = shakeAt(k + 1);
      expect(Math.hypot(o.camera!.x - want.x, o.camera!.y - want.y)).toBeLessThan(0.3);
      // What is left after taking it out is the bar's own movement.
      expect(Math.abs(o.y! - o.camera!.y - barAt(k + 1).y)).toBeLessThan(0.7);
    });
  });

  it("is close to zero for a camera at rest", () => {
    for (const o of follow(20, (i) => render({ w: W, h: H, plate: barAt(i), noiseSeed: i + 1 }))) {
      expect(Math.hypot(o.camera!.x, o.camera!.y)).toBeLessThan(0.15);
    }
  });

  it("is unknown in front of a blank wall", () => {
    for (const o of follow(6, (i) => render({ w: W, h: H, plate: barAt(i), noiseSeed: i + 1, flat: true }))) expect(o.camera).toBeNull();
  });
});

describe("steady", () => {
  const frames = (): TrackedFrame[] => Array.from({ length: 40 }, (_, i) => ({
    t: i / 10, bar: { x: 100 + i, y: 200 + 2 * i, radius: 50, score: 1 }, pose: i % 3 ? null : [{ x: 10 + i, y: 20 + 2 * i, score: 1 }], world: null,
  }));
  const shifts = (f: TrackedFrame[], skip: (i: number) => boolean) =>
    new Map<TrackedFrame, Shift | null>(f.map((g, i) => [g, skip(i) ? null : { x: i / 2, y: i }]));

  it("moves bar and pose together and bridges a single unknown frame", () => {
    const f = frames();
    expect(steady(f, shifts(f, (i) => i === 17), 2)).toBe(true);
    for (const g of f) {
      expect(g.bar.x).toBeCloseTo(100, 6);
      expect(g.bar.y).toBeCloseTo(200, 6);
      if (g.pose) expect([g.pose[0]!.x, g.pose[0]!.y]).toEqual([10, 20]);
    }
  });

  it("changes nothing when the camera was lost for part of the clip", () => {
    const f = frames(), before = structuredClone(f);
    expect(steady(f, shifts(f, (i) => i > 20), 2)).toBe(false);
    expect(f).toEqual(before);
  });
});
