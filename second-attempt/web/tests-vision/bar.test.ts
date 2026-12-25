import { describe, expect, it } from "vitest";
import { BarTracker } from "@/vision/bar";
import { findCircle } from "@/vision/circle";
import { type Plate, blurred, render, renderBumper } from "./synthetic";

const W = 480, H = 360, FPS = 30;

function run(n: number, truth: (i: number) => Plate | null, extra: (i: number) => object = () => ({})) {
  const first = truth(0)!;
  const tracker = new BarTracker(render({ w: W, h: H, plate: first, ...extra(0) }), { x: first.x, y: first.y, radius: first.r }, 0);
  return Array.from({ length: n - 1 }, (_, k) => {
    const i = k + 1, plate = truth(i);
    const obs = tracker.update(render({ w: W, h: H, plate, noiseSeed: i + 1, ...extra(i) }), i / FPS);
    return { i, plate, obs, err: obs.x === null || !plate ? null : Math.hypot(obs.x - plate.x, obs.y! - plate.y) };
  });
}
const rmse = (r: { err: number | null }[]) => Math.sqrt(r.reduce((s, q) => s + q.err! ** 2, 0) / r.length);

describe("BarTracker against known motion", () => {
  it("follows sub-pixel motion through two reps without drifting", () => {
    const out = run(120, (i) => ({ x: 240 + 6 * Math.sin(i / 11), y: 180 - 90 * Math.sin((i / 60) * 2 * Math.PI), r: 42 }));
    expect(out.every((o) => o.err !== null)).toBe(true);
    expect(rmse(out)).toBeLessThan(0.3);
    expect(out.at(-1)!.err!).toBeLessThan(0.4);
  });

  it("follows a plate that spins, grows and dims", () => {
    const out = run(60, (i) => ({ x: 200 + i * 0.7, y: 250 - i * 2.3, r: 40 * (1 + i * 0.003), spin: i * 0.06 }), (i) => ({ gain: 1 - i * 0.004 }));
    expect(out.every((o) => o.err !== null)).toBe(true);
    expect(rmse(out)).toBeLessThan(0.4);
    const last = out.at(-1)!;
    expect(Math.abs(last.obs.radius! / last.plate!.r - 1)).toBeLessThan(0.015);
  });

  it("follows a plain black plate by its rim", () => {
    const out = run(60, (i) => ({ x: 240, y: 180 - 90 * Math.sin((i / 60) * 2 * Math.PI), r: 42 }), () => ({ plain: true }));
    expect(out.every((o) => o.err !== null)).toBe(true);
    expect(rmse(out)).toBeLessThan(0.5);
  });

  it("holds on through motion blur at 2 m/s", () => {
    // 2 m/s with a 45 px radius (0.225 m) at 30 fps is 13 px a frame; a 1/60 s shutter smears half of it.
    const at = (i: number) => ({ x: 240, y: 300 - 13.3 * i, r: 45 });
    const tracker = new BarTracker(render({ w: W, h: H, plate: at(0) }), { x: 240, y: 300, radius: 45 }, 0);
    for (let i = 1; i < 18; i++) {
      const o = tracker.update(blurred({ w: W, h: H, plate: at(i), noiseSeed: i }, 0, 6.7), i / FPS);
      expect(Math.hypot(o.x! - 240, o.y! - at(i).y)).toBeLessThan(1);
      expect(o.score).toBeGreaterThan(0.5);
    }
  });

  it("stays accurate with a quarter of the plate covered", () => {
    const out = run(40, (i) => ({ x: 240, y: 260 - i * 3, r: 42 }), (i) => (i > 8 && i < 30 ? { occluder: { x0: 255, x1: 276 } } : {}));
    for (const o of out) if (o.err !== null) expect(o.err).toBeLessThan(2);
    expect(out.filter((o) => o.err === null).length).toBeLessThan(5);
  });

  it("reports nothing behind an occluder, then finds the plate again", () => {
    const hidden = (i: number) => i >= 15 && i < 30;
    const out = run(45, (i) => ({ x: 240, y: 220 - i * 2, r: 40 }), (i) => (hidden(i) ? { occluder: { x0: 180, x1: 300 } } : {}));
    for (const o of out.filter((o) => hidden(o.i))) expect(o.obs).toMatchObject({ x: null, y: null, radius: null, score: 0 });
    const seen = out.filter((o) => !hidden(o.i));
    expect(seen.every((o) => o.err !== null)).toBe(true);
    expect(rmse(seen)).toBeLessThan(0.4);
  });

  it("is lost, not on the wall, once the plate leaves the frame", () => {
    const out = run(50, (i) => ({ x: 300 + i * 7, y: 180, r: 40 }));
    for (const o of out) {
      if (o.plate!.x < W - 40) expect(o.err!).toBeLessThan(0.6);
      if (o.plate!.x > W) expect(o.obs.x).toBeNull();
    }
  });

  it("does not jump to a wall when the plate vanishes", () => {
    const out = run(20, (i) => (i < 5 ? { x: 240, y: 180, r: 40 } : null));
    for (const o of out.slice(5)) expect(o.obs.score).toBe(0);
  });
});

describe("findCircle", () => {
  it("snaps an off-centre tap to the rim", () => {
    const img = render({ w: W, h: H, plate: { x: 251.3, y: 140.6, r: 44.5 } });
    const c = findCircle(img, { x0: 160, y0: 60, x1: 340, y1: 230 }, 0.5, { x: 268, y: 128 })!;
    expect(Math.hypot(c.x - 251.3, c.y - 140.6)).toBeLessThan(0.6);
    expect(Math.abs(c.radius - 44.5)).toBeLessThan(0.7);
  });

  const taps = [[0, 0], [0.15, 0.1], [-0.5, 0.3], [0.1, -0.6], [0.6, 0.2]] as const;
  const tapOn = (img: ReturnType<typeof render>, b: { x: number; y: number; r: number }) =>
    taps.map(([u, v]) => {
      const x = b.x + u * b.r, y = b.y + v * b.r;
      return findCircle(img, { x0: x - 1.3 * b.r, y0: y - 1.3 * b.r, x1: x + 1.3 * b.r, y1: y + 1.3 * b.r }, 0.45, { x, y });
    });

  it.each([
    ["a mid-grey plate", { paint: 60, wall: 115 }],
    ["a plate with the far plate showing behind it", { paint: 62, wall: 110, farPlate: true }],
    ["a pale plate", { paint: 150, wall: 95 }],
  ])("measures the rim, not the hub or a printed ring, of %s", (_, look) => {
    const b = { x: 231.4, y: 236.2, r: 80, ...look };
    for (const c of tapOn(renderBumper(W, 460, b), b)) {
      expect(Math.abs(c!.radius / b.r - 1)).toBeLessThan(0.04);
      expect(Math.hypot(c!.x - b.x, c!.y - b.y)).toBeLessThan(0.04 * b.r);
      expect(c!.score).toBeGreaterThan(0.4);
    }
  });

  it.each([24, 32, 45])("never passes off the hub of a black plate on a wall of grey level %i as the rim", (level) => {
    const b = { x: 231.4, y: 236.2, r: 80, paint: 26, wall: level };
    for (const c of tapOn(renderBumper(W, 460, b), b)) {
      if (c && c.score >= 0.4) expect(Math.abs(c.radius / b.r - 1)).toBeLessThan(0.04);
    }
  });

  it("asks for confirmation when an even wall could be the rest of a larger plate", () => {
    const b = { x: 231.4, y: 236.2, r: 80, paint: 150, wall: 50 };
    for (const c of tapOn(renderBumper(W, 460, b), b)) {
      expect(Math.abs(c!.radius / b.r - 1)).toBeLessThan(0.04);
      expect(c!.score).toBeLessThan(0.4);
    }
  });

  it("finds nothing on a bare wall", () => {
    expect(findCircle(render({ w: W, h: H, plate: null }), { x0: 0, y0: 0, x1: W, y1: H }, 0.5)).toBeNull();
  });
});
