import { describe, expect, it } from "vitest";
import type { Measure, Rep, SetAnalysis } from "@/contracts";
import { buildCard, finding, fitStrobe, type Format, ringStep, rings, subjectOf } from "./card";
import { balance, wrap } from "./draw";

const m = (value: number | null, unit: string, sigma: number | null = null): Measure => ({ value, unit, sigma, basis: value == null ? "unavailable" : "measured" });
const rep = (index: number, start: number, end: number, over: Partial<Rep> = {}): Rep => ({
  index, eccentric: null, concentric: { start_s: start, end_s: end }, outcome: "completed", outcome_confidence: 1, mean_velocity: m(0.5, "m/s", 0.02), peak_velocity: m(0.5, "m/s"),
  rom: m(0.5, "m"), eccentric_duration: m(null, "s"), concentric_duration: m(end - start, "s"), pause_duration: m(null, "s"), sticking_velocity: m(null, "m/s"), sticking_height: m(null, "%"),
  path_deviation: m(0, "m"), depth: m(null, "m"), ...over,
});
/** Rep 1 climbs 0.5 m in 1 s. Rep 2 climbs 0.2 m in 2 s and is missed. 20 samples a second. */
const t = Array.from({ length: 81 }, (_, i) => i / 20);
const y = t.map((s) => (s <= 1 ? 0.5 * s : s < 2 ? 0.5 - 0.5 * (s - 1) : 0.1 * (s - 2)));
const set = (over: Partial<SetAnalysis> = {}): SetAnalysis => ({
  id: "x", created_at: "2026-01-01T00:00:00Z", lift: "squat", load_kg: 180, is_demo: false,
  video: { width: 100, height: 200, fps: 20, duration_s: 4, analysed_fps: 20 }, calibration: { method: "plate_diameter", metres_per_pixel: 0.005, plate_diameter_m: 0.45 },
  trajectory: { t, x_m: t.map(() => 0), y_m: y, v_mps: t.map(() => 0.5), v_sigma_mps: null, a_mps2: null, x_px: t.map(() => 0), y_px: y.map((v) => v / 0.005), tracked: t.map(() => true) },
  reps: [rep(1, 0, 1), rep(2, 2, 4, { outcome: "failed", mean_velocity: m(0.1, "m/s", 0.01) })],
  metrics: { reps_detected: 2, velocity_loss: m(null, "%"), best_mean_velocity: m(0.5, "m/s"), rom_variability: m(null, "%"), tracking_coverage: 1 }, issues: [],
  comparison: { reference_label: "", reference_rep: 1, subject_rep: 2, dtw_distance: 0, dtw_path: [], grid: [], reference_velocity: [], subject_velocity: [], velocity_sigma: [], diverges_at: m(null, "%"), summary: "" },
  failure: { hypotheses: [], summary: "Rep 2 failed at about 40% of the way up. Best supported explanation: x.", limits: [] }, reconstruction: null, ...over,
});
const format: Format = { weight: (kg) => `${kg} kg`, measure: (x) => (x.value == null ? null : { value: x.value.toFixed(2), sigma: x.sigma == null ? null : x.sigma.toFixed(2), unit: x.unit }) };

describe("what the image says", () => {
  it("pairs the missed rep with the best one and prints measured speeds only", () => {
    const card = buildCard(set(), format)!;
    expect(card.columns.map((c) => [c.name, c.speed])).toEqual([["Rep 1, made", "mean 0.50 \u00b1 0.02 m/s"], ["Rep 2, missed", "mean 0.10 \u00b1 0.01 m/s"]]);
    expect(card.headline).toBe("Rep 2 failed at about 40% of the way up.");
    expect([card.load, card.synthetic, card.notes]).toEqual(["180 kg", false, []]);
    expect(card.lockout).toBeCloseTo(0.5);
  });
  it("marks demo data, and leaves out what is not there", () => {
    const missed = rep(1, 2, 4, { outcome: "failed", mean_velocity: m(null, "m/s") });
    const card = buildCard(set({ is_demo: true, load_kg: null, reps: [missed], comparison: null }), format)!;
    expect(card.synthetic).toBe(true);
    expect([card.load, card.lockout, card.columns.length, card.columns[0]!.speed]).toEqual([null, null, 1, "speed not measured"]);
  });
  it("draws no plate size without a scale", () => {
    const base = set();
    const card = buildCard({ ...base, trajectory: { ...base.trajectory, x_m: null, y_m: null, v_mps: null } }, format)!;
    expect([card.plateRadius, card.topSpeed]).toEqual([null, null]);
  });
  it("prints what weakens the reading", () => {
    const issues = [{ code: "noisy_track", severity: "warn" as const, message: "" }, { code: "rep_hidden", severity: "warn" as const, message: "" }];
    expect(buildCard(set({ issues }), format)!.notes).toEqual(["Jittery track, so speeds are rough.", "A rep may be missing."]);
  });
  it("makes no image without a rep", () => expect(buildCard(set({ reps: [], comparison: null }), format)).toBeNull());
  it("leads with the closest rep when every rep was made", () => {
    const summary = "No rep failed. This set was closest to breaking in rep 1, at about 4.5% of the way up. More.";
    const all = set({ reps: [rep(1, 0, 1), rep(2, 2, 4)], comparison: null, failure: { hypotheses: [], summary, limits: [] } });
    expect(finding(all)).toEqual({ headline: "No rep failed.", rest: ["This set was closest to breaking in rep 1, at about 4.5% of the way up.", "More."] });
    expect(buildCard(all, format)!.headline).toMatch(/^This set was closest/);
    expect(buildCard({ ...all, reps: [rep(1, 0, 1)] }, format)!.headline).toBe("No rep failed.");
    expect(subjectOf(all)?.index).toBe(2);
  });
});

describe("strobe", () => {
  it("spaces equal times by the distance the bar covered", () => {
    const heights = rings(set(), rep(1, 0, 1), 0.2).map((r) => r.y);
    [0, 0.1, 0.2, 0.3, 0.4, 0.5].forEach((h, i) => expect(heights[i]).toBeCloseTo(h));
    expect(rings(set(), rep(2, 2, 4), 0.2).map((r) => r.y).at(-1)).toBeCloseTo(0.2);
  });
  it("draws nothing where the plate was not seen", () => {
    const base = set();
    const a = { ...base, trajectory: { ...base.trajectory, tracked: t.map((s) => s < 0.35 || s > 0.45) } };
    expect(rings(a, rep(1, 0, 1), 0.2).map((r) => Number(r.y.toFixed(2)))).toEqual([0, 0.1, 0.3, 0.4, 0.5]);
    expect(buildCard(a, format)!.notes).toEqual(["Gaps: plate not seen."]);
  });
  it("uses one step for both reps, long enough to keep them readable", () => {
    expect(ringStep([1.3, 1.6])).toBe(0.1);
    expect(ringStep([4.5])).toBe(0.25);
  });
  it("puts both reps on one scale, inside the box", () => {
    const { columns, plateRadius } = buildCard(set(), format)!;
    const box = { x: 10, y: 20, w: 800, h: 475 };
    const fit = fitStrobe(columns, plateRadius!, { lo: 0, hi: 0.5 }, box);
    expect(fit.scale).toBeCloseTo(500); // 0.5 m of travel plus one 0.45 m plate in 475 px
    expect(fit.ring).toBeCloseTo(112.5);
    const [x1, top] = fit.place(0, columns[0]!.rings.at(-1)!);
    const [x2, stop] = fit.place(1, columns[1]!.rings.at(-1)!);
    expect([x1, x2]).toEqual([210, 610]);
    expect(top - fit.ring).toBeCloseTo(20);
    expect(stop - top).toBeCloseTo(0.3 * 500);
  });
});

describe("text", () => {
  const ctx = { measureText: (s: string) => ({ width: s.length * 10 }) as TextMetrics };
  it("wraps, and balances without adding a line", () => {
    expect(wrap(ctx, "aaaa bbbb cccc dd", 150)).toEqual(["aaaa bbbb cccc", "dd"]);
    expect(balance(ctx, "aaaa bbbb cccc dd", 150)).toEqual(["aaaa bbbb", "cccc dd"]);
  });
});
