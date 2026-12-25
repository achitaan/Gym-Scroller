import type { Call, CallBoard, CallDuel, Caller, CallGuess, Lift } from "@/contracts";
import { LIFTS } from "@/ui/words";
import { callerApp } from "../coach/appName";

export const EASE = 5;           // points per press of a button; the slider and the arrow keys go one by one
export const LOWEST = 1, HIGHEST = 99;

/** Plain words for a chance in whole percents. The number always stands next to them. */
export function chanceWords(percent: number): string {
  if (percent >= 97) return "Almost certain";
  if (percent >= 90) return "Very likely";
  if (percent >= 75) return "Likely";
  if (percent >= 60) return "More likely than not";
  if (percent > 40) return "About even";
  if (percent > 25) return "More likely a miss";
  if (percent > 10) return "Unlikely";
  if (percent > 3) return "Very unlikely";
  return "Almost no chance";
}

/** 72 becomes "about 14 times in 20", which people judge better than a percentage. */
export function inTwenty(percent: number): string {
  const n = Math.round(percent / 5);
  if (n <= 0) return "less than once in 20 tries";
  if (n >= 20) return "all but every 20th time";
  return n === 1 ? "about once in 20 tries" : `about ${n} times in 20`;
}

/** Two AI apps can share a name, so the id tells them apart. */
export const key = (c: Caller) => `${c.by}:${c.id ?? c.name ?? ""}`;
export const nameOf = (c: Caller, start = true): string =>
  c.by === "you" ? (start ? "You" : "you") : c.by === "app" ? (start ? "The app" : "the app") : callerApp(c, start);

export function list(names: string[]): string {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
}

export const ownNumber = (call: Call): CallGuess | undefined => call.guesses?.find((g) => g.caller.by === "you");
export const settled = (call: Call) => call.status === "made" || call.status === "missed";
/** How far off a number was, in points. Without the outcome there is nothing to be off from. */
export const pointsOff = (g: CallGuess, made: boolean) => Math.round(Math.abs((made ? 1 : 0) - g.p_make) * 100);

export function closestText(call: Call): string | null {
  const who = call.closest ?? [];
  const counted = (call.guesses ?? []).filter((g) => g.counts !== false).length;
  if (!settled(call) || !who.length || counted < 2) return null;       // alone, nobody is closest
  if (who.length === counted) return "All equally close.";
  const [first, ...rest] = who.map((c, i) => nameOf(c, i === 0));
  const verb = rest.length || who[0]!.by === "you" ? "were" : "was";
  return `${list([first!, ...rest])} ${verb} closest.`;
}

export function outcomeText(call: Call): string {
  const reps = call.settled_set?.reps ?? 0;
  if (call.status === "made") return "Made";
  if (call.status === "missed") return call.note ? "Missed" : `Missed, ${reps} of ${call.reps} ${call.reps === 1 ? "rep" : "reps"}`;
  return call.status === "void" ? "Not scored" : "Open";
}

export const duelTitle = (d: CallDuel) => `${nameOf(d.a)} and ${nameOf(d.b, false)}`;

/** The text ends up in an address bar, so it names the call and holds nothing about the lifter. */
export const callPrompt = (id: string) =>
  `Use Second Attempt and look at my open call ${id}. Read my recent training of that lift, decide how likely I am to make the set, and record your number with one reason. Do not guess what the app or I said.`;

/** The lift a new call starts with: the one asked for, else the first with recent sets that the app has a number for. */
export function firstLift(board: Pick<CallBoard, "recent_sets" | "no_number">, asked: string | null): Lift {
  const able = [...board.recent_sets.map((s) => s.lift), ...LIFTS].find((l) => !board.no_number[l]);
  return LIFTS.find((l) => l === asked) ?? able ?? "squat";
}

const WEEK_MS = 7 * 86_400_000;
export type News = { kind: "waiting" | "settled"; call: Call } | { kind: "invite" } | { kind: "none" };
/** What Today should mention: a call that waits for a number, a fresh result, or the invitation if any lift can be called. */
export function news({ calls, nothing_to_call }: Pick<CallBoard, "calls" | "nothing_to_call">, now: number): News {
  const waiting = calls.find((c) => c.needs_your_number);
  if (waiting) return { kind: "waiting", call: waiting };
  const fresh = calls.filter((c) => settled(c) && ownNumber(c) && now - Date.parse(c.settled_on ?? "") < WEEK_MS)
    .sort((a, b) => Date.parse(b.settled_on!) - Date.parse(a.settled_on!))[0];
  if (fresh) return { kind: "settled", call: fresh };
  return { kind: nothing_to_call ? "none" : "invite" };
}
