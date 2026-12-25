import { describe, expect, it } from "vitest";
import type { Call, Caller, CallGuess } from "@/contracts";
import { callPrompt, chanceWords, closestText, firstLift, inTwenty, key, news, outcomeText, pointsOff } from "./words";

const you: Caller = { by: "you" }, app: Caller = { by: "app" }, claude: Caller = { by: "ai", name: "Claude" };
const guess = (caller: Caller, p_make: number, counts = true): CallGuess => ({ caller, p_make, given_at: "2026-06-01T10:00:00Z", counts });
const call = (more: Partial<Call>): Call => ({
  id: "c1", created_at: "2026-06-01T10:00:00Z", lift: "squat", weight_kg: 180, reps: 3, status: "open", needs_your_number: false,
  called: [], guesses: [], open_until: "2026-06-22T10:00:00Z", ...more,
});

describe("chances in words", () => {
  it("covers every whole percent without a gap, from bad to good", () => {
    const words = Array.from({ length: 99 }, (_, i) => chanceWords(i + 1));
    expect(new Set(words).size).toBe(9);
    expect([words[0], words[49], words[98]]).toEqual(["Almost no chance", "About even", "Almost certain"]);
  });
  it("says it as a count", () => {
    expect([1, 5, 50, 72, 85, 99].map(inTwenty)).toEqual([
      "less than once in 20 tries", "about once in 20 tries", "about 10 times in 20", "about 14 times in 20", "about 17 times in 20", "all but every 20th time"]);
  });
});

describe("results", () => {
  it("measures the distance to what happened", () => {
    expect(pointsOff(guess(you, 0.8), true)).toBe(20);
    expect(pointsOff(guess(you, 0.8), false)).toBe(80);
  });
  it("names who was closest", () => {
    const three = [guess(you, 0.8), guess(app, 0.6), guess(claude, 0.8)];
    expect(closestText(call({ status: "made", guesses: three, closest: [you, claude] }))).toBe("You and Claude were closest.");
    expect(closestText(call({ status: "missed", guesses: three, closest: [app] }))).toBe("The app was closest.");
    expect(closestText(call({ status: "made", guesses: three, closest: [you] }))).toBe("You were closest.");
    expect(closestText(call({ status: "made", guesses: [guess(you, 0.8), guess(app, 0.8)], closest: [you, app] }))).toBe("All equally close.");
    expect(closestText(call({ guesses: three }))).toBeNull();
    expect(closestText(call({ status: "made", guesses: [guess(you, 0.9, false), guess(app, 0.6)], closest: [app] }))).toBeNull();
  });
  it("keeps two apps of one name apart, and one app that changed its name together", () => {
    expect(key({ ...claude, id: "claude:claude.ai" })).not.toBe(key({ ...claude, id: "client:1" }));
    expect(key({ ...claude, id: "client:1" })).toBe(key({ by: "ai", name: "Claude 2", id: "client:1" }));
  });
  it("says what the set came to", () => {
    expect(outcomeText(call({ status: "missed", settled_set: { index: 0, weight_kg: 180, reps: 2 } }))).toBe("Missed, 2 of 3 reps");
    expect(outcomeText(call({ status: "made" }))).toBe("Made");
  });
});

describe("what Today mentions", () => {
  const now = Date.parse("2026-06-10T10:00:00Z");
  const done = call({ id: "old", status: "made", guesses: [guess(you, 0.8)], settled_on: "2026-06-08T10:00:00Z" });
  const board = (calls: Call[], nothing_to_call: string | null = null) => ({ calls, nothing_to_call });
  it("puts a call that waits for a number first", () => {
    expect(news(board([done, call({ needs_your_number: true })]), now)).toMatchObject({ kind: "waiting", call: { id: "c1" } });
  });
  it("invites only a lifter whose log has a lift to call", () => {
    expect(news(board([]), now)).toEqual({ kind: "invite" });
    expect(news(board([], "Your log has none of the three."), now)).toEqual({ kind: "none" });
    expect(news(board([done], "Your log has none of the three."), now)).toMatchObject({ kind: "settled" });
  });
  it("mentions a result for a week, and only of a call the lifter took part in", () => {
    expect(news(board([done]), now)).toMatchObject({ kind: "settled", call: { id: "old" } });
    expect(news(board([done]), now + 7 * 86_400_000)).toEqual({ kind: "invite" });
    expect(news(board([{ ...done, guesses: [guess(app, 0.8)] }]), now)).toEqual({ kind: "invite" });
  });
});

it("starts the form with a lift the app can call, unless another one was asked for", () => {
  const recent_sets = (["squat", "bench"] as const).map((lift) => ({ lift, weight_kg: 100, reps: 3, day: "2026-06-01" }));
  expect(firstLift({ recent_sets, no_number: {} }, null)).toBe("squat");
  expect(firstLift({ recent_sets, no_number: { squat: "Too few sessions." } }, null)).toBe("bench");
  expect(firstLift({ recent_sets: [], no_number: { squat: "None.", bench: "None." } }, null)).toBe("deadlift");
  expect(firstLift({ recent_sets, no_number: { squat: "Too few sessions." } }, "squat")).toBe("squat");
  expect(firstLift({ recent_sets, no_number: {} }, "curl")).toBe("squat");
});

it("puts nothing about the lifter into the address of the AI app", () => {
  expect(callPrompt("abc")).toContain("abc");
  expect(callPrompt("abc")).not.toMatch(/\d/);
});
