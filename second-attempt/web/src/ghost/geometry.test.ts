import { describe, expect, it, vi } from "vitest";
import type { RecordingAnalysis } from "./contracts.gen";
import { followPlan } from "./engine";
import { applySim, cameraOffset, commonWindow, compose, frameIndexAt, lookup, registration, seekTime, sizeRatio, subjectTimeFor } from "./geometry";
import { format, parse } from "./route";
import { Seeker } from "./seeker";

const vfr = [0, 0.033, 0.066, 0.12, 0.153].map((t) => ({ t }));

describe("frame lookup", () => {
  it("returns the frame on screen, on variable frame rate", () => {
    expect([-1, 0, 0.032, 0.033, 0.1, 0.12, 9].map((t) => frameIndexAt(vfr, t))).toEqual([0, 0, 0, 1, 2, 3, 4]);
    expect(frameIndexAt([], 1)).toBe(-1);
  });
  it("seeks to a time that lands on the same frame", () => vfr.forEach((_, i) => expect(frameIndexAt(vfr, seekTime(vfr, i))).toBe(i)));
});

describe("registration", () => {
  const a = { x: 300, y: 700 }, b = { x: 500, y: 400 }, o = { x: 0, y: 0 };
  it("puts both anchors on the same pixel and scales lengths", () => {
    const t = registration({ k: 0.5, mx: 1, a, b }, o, o);
    expect(applySim(t, b)).toEqual(a);
    expect(applySim(t, { x: 500, y: 300 })).toEqual({ x: 300, y: 650 });
  });
  it("mirrors about the anchor", () => {
    const t = registration({ k: 2, mx: -1, a, b }, o, o);
    expect(applySim(t, b)).toEqual(a);
    expect(applySim(t, { x: 510, y: 400 })).toEqual({ x: 280, y: 700 });
  });
  it("follows each camera", () => {
    const t = registration({ k: 1, mx: 1, a, b }, { x: 5, y: 0 }, { x: 0, y: -8 });
    expect(applySim(t, { x: 500, y: 392 })).toEqual({ x: 305, y: 700 });
  });
  it("composes in order", () => {
    const p = { x: 3, y: 4 }, u = { k: 2, mx: -1 as const, tx: 1, ty: 2 }, w = { k: 3, mx: 1 as const, tx: 5, ty: 7 };
    expect(applySim(compose(w, u), p)).toEqual(applySim(w, applySim(u, p)));
  });
  it("keeps the shared window inside both videos", () => {
    const w = commonWindow({ k: 0.5, mx: -1, a, b }, { width: 720, height: 1280 }, { width: 1080, height: 1920 });
    expect(w.left).toBeLessThanOrEqual(290); expect(w.right).toBeLessThanOrEqual(250); expect(w.up).toBe(200); expect(w.down).toBe(580);
  });
  const an = (unit: string, per_px: number, r: number, compensated = false) => ({
    motion: { scale: { unit, per_px } },
    track: { calibration: { plate_diameter_m: 0.45 }, camera: { compensated }, frames: [{ i: 0, t: 0, x: 10, y: 10, cx: 7, cy: 12, sy: r }] },
  }) as unknown as RecordingAnalysis;
  it("takes size from the scale, then from the plate", () => {
    expect(sizeRatio(an("m", 0.002, 100), an("m", 0.001, 100))).toEqual({ k: 0.5, from: "scale" });
    expect(sizeRatio(an("px", 1, 100), an("m", 0.001, 50))).toEqual({ k: 2, from: "plate" });
  });
  it("only shifts paths when the camera was compensated", () => {
    expect(cameraOffset(an("m", 1, 1, true).track, 0)).toEqual({ x: 3, y: -2 });
    expect(cameraOffset(an("m", 1, 1).track, 0)).toEqual({ x: 0, y: 0 });
  });
});

describe("lookups", () => {
  it("never interpolates across a long gap or past the ends", () => {
    expect(lookup([0, 0.1, 1], [0, 1, 2], 0.05)).toBeCloseTo(0.5);
    expect(lookup([0, 0.1, 1], [0, 1, 2], 0.5)).toBeNull();
    expect(lookup([0, 0.1], [0, 1], 0.3)).toBeNull();
  });
  it("inverts a time map", () => {
    const m = { reference: { recording_id: "a", rep: 1 }, s_t: [1, 2, 3], r_t: [5, 5.5, 7], held: [false, false, false] };
    expect(subjectTimeFor(m, 5.25)).toBeCloseTo(1.5);
    expect(subjectTimeFor(m, 8)).toBeNull();
  });
});

describe("seek coalescing", () => {
  it("runs one at a time and skips stale targets", async () => {
    const done: (() => void)[] = [], started: number[] = [], shown: number[] = [];
    const s = new Seeker<number>((v) => { started.push(v); return new Promise<void>((r) => done.push(r)); }, (v) => shown.push(v));
    s.request(1); s.request(2); s.request(3);
    expect(started).toEqual([1]);
    done[0]!(); await vi.waitFor(() => expect(started).toEqual([1, 3]));
    done[1]!(); await s.whenIdle();
    expect(shown).toEqual([1, 3]);
  });
  it("announces nothing after cancel", async () => {
    let end = () => {}; const shown: number[] = [];
    const s = new Seeker<number>(() => new Promise<void>((r) => { end = r; }), (v) => shown.push(v));
    s.request(1); s.cancel(); end(); await s.whenIdle();
    expect(shown).toEqual([]);
  });
});

describe("following the subject", () => {
  const base = { target: 1, shown: 1, rate: 1, slope: 1, held: false, frame: 1 / 30 };
  it("plays, nudges, reseeks, steps and holds", () => {
    expect(followPlan(base)).toEqual({ do: "play", rate: 1 });
    const late = followPlan({ ...base, shown: 0.93 });
    expect(late.do === "play" && late.rate).toBeGreaterThan(1);
    expect(followPlan({ ...base, shown: 0.5 }).do).toBe("reseek");
    expect(followPlan({ ...base, rate: 0.1, slope: 0.3 }).do).toBe("step");
    expect(followPlan({ ...base, held: true }).do).toBe("hold");
  });
});

it("round-trips a comparison through the address bar", () => {
  const r = parse("#ghost/compare/a.2/vs_pr/phase/b.1,c.3");
  expect(r.page === "compare" && r.request.references).toEqual([{ recording_id: "b", rep: 1 }, { recording_id: "c", rep: 3 }]);
  expect(format(r)).toBe("#ghost/compare/a.2/vs_pr/phase/b.1,c.3");
  expect(parse("#ghost/compare/a.2/nope/phase/b.1").page).toBe("library");
});
