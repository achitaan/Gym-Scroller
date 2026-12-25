import type { ComparisonKind, Lift, Recording, RepOutcome, ReviewSpan, SyncMode } from "./contracts.gen";

export const LIFT: Record<Lift, string> = { squat: "Squat", bench: "Bench press", deadlift: "Deadlift" };
export const LIFTS: Lift[] = ["squat", "bench", "deadlift"];
export const OUTCOME: Record<RepOutcome, string> = { completed: "Made", failed: "Missed", uncertain: "Unclear" };

export const KINDS: { value: ComparisonKind; label: string; why: string }[] = [
  { value: "vs_pr", label: "Against a PR", why: "This rep next to your best at this lift." },
  { value: "success_vs_fail", label: "Made against missed", why: "Where a missed rep left the path of a made one." },
  { value: "first_vs_last", label: "First against last", why: "What fatigue changed within a set." },
  { value: "same_load", label: "Same load, different day", why: "The same weight, weeks or months apart." },
  { value: "technique", label: "Technique change", why: "Two variations, such as stance or grip." },
  { value: "vs_reference", label: "Any reference", why: "Any rep you choose, or several." },
];
export const MODES: { value: SyncMode; label: string; short: string; why: string }[] = [
  { value: "real_time", label: "Real time", short: "Time", why: "Both start the drive together and run at true speed. The slower rep falls behind." },
  { value: "position", label: "Bar height", short: "Height", why: "The ghost waits until its bar is at the same height as yours." },
  { value: "phase", label: "Phase", short: "Phase", why: "Descent, pause and drive are matched to each other, whatever their length." },
  { value: "reference_band", label: "Normal range", short: "Range", why: "This rep against the spread of three or more reference reps." },
];
export const REVIEW: Record<ReviewSpan["reason"], string> = {
  low_score: "The tracker was unsure here", occluded: "Something covered the plate", jump: "The bar position jumped",
  lost: "The bar was lost", ambiguous: "More than one plate looked right", boundary: "The rep start or end is unclear",
};
export const CHANNEL = { vertical: "bar height", horizontal: "bar drift", elapsed: "timing", velocity: "bar speed", acceleration: "acceleration" } as const;

export const day = (iso?: string | null) => {
  if (!iso) return null;
  const d = new Date(iso.length === 10 ? `${iso}T12:00:00` : iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });
};
export const recordedOn = (r: Recording) => day(r.meta.recorded_on) ?? "No date";
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const clock = (s: number) => `${s <= -0.005 ? "\u2212" : ""}${Math.abs(s).toFixed(2)}`;
/** Demo status is always shown separately, so the label does not repeat it. */
export const short = (label: string) => label.replace(/^Demo\s*[·:-]\s*/, "");
