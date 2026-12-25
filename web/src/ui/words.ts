import type { ExperimentStatus, Lift, LiftProgress, TrendVerdict } from "@/contracts";
import { shortDate } from "./dates";

export const LIFTS: Lift[] = ["squat", "bench", "deadlift"];
export const LIFT_NAME: Record<Lift, string> = { squat: "Squat", bench: "Bench press", deadlift: "Deadlift" };
export const TREND: Record<TrendVerdict, { label: string; glyph: "up" | "level" | "downward" | "none" }> = {
  improving: { label: "Going up", glyph: "up" },
  flat: { label: "No clear change", glyph: "level" },
  declining: { label: "Going down", glyph: "downward" },
  not_enough_data: { label: "Not enough sets yet", glyph: "none" },
};
/** A lift can show no change now and still have stepped up recently, so say since when. */
export function trendLabel(p: LiftProgress): string {
  const since = p.change_points?.at(-1);
  return p.verdict === "flat" && since ? `No clear change since ${shortDate(since)}` : TREND[p.verdict].label;
}
export const STATUS: Record<ExperimentStatus, string> = {
  proposed: "Not started", running: "Running", ready_to_read: "Ready to read", concluded: "Finished", abandoned: "Abandoned",
};
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
/** A chance. Our estimates are never certain, so it does not round to 0% or 100%. */
export const chance = (p: number) => (p >= 0.995 ? "over 99%" : p < 0.005 ? "under 1%" : `${Math.round(p * 100)}%`);
/** A share of things that were counted, where none and all are real answers. */
export const percent = (p: number) => (p <= 0 || p >= 1 ? `${Math.round(p * 100)}%` : chance(p));
/** Said once on every page that prints a ±. */
export const PLUS_MINUS = "± is one standard deviation: the true value is inside about two times in three.";
