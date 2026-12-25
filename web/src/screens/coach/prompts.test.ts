import { describe, expect, it } from "vitest";
import manual from "../../../../docs/TESTING.md?raw";
import type { AiConnection, AiOverview, CoachNote, Experiment, RoutineProposal } from "@/contracts";
import { askApps, askUrl, claudeConnectUrl, isUnseen, needsCopy, newestFirst, questionsFor, setPrompt, suggestedEdits, suggestedTests, testPrompt } from "./prompts";

const connection = (kind: AiConnection["kind"], shares_training = false): AiConnection =>
  ({ id: kind, app_name: kind, kind, returns_to: "", shares_training, created_at: "2026-12-01T00:00:00Z" });
const overview = (connections: AiConnection[] = [], more: Partial<AiOverview> = {}): AiOverview =>
  ({ server_url: "https://sa.example/mcp", reachable: true, connections, notes: [], training_kinds: ["claude"], filmed_sets: 1, ...more });
const at = (id: string, created_at: string, more = {}) => ({ id, created_at, ...more });
const ids = (items: { id: string }[]) => items.map((i) => i.id);

describe("links", () => {
  it("opens Claude's dialog with the name and the address filled in", () => {
    expect(claudeConnectUrl("https://sa.example/mcp"))
      .toBe("https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Second%20Attempt&connectorUrl=https%3A%2F%2Fsa.example%2Fmcp");
  });
  it("carries the whole question, whatever it contains", () => {
    const prompt = "Is 5% & 4 = #1?\nüber";
    for (const [app, start] of [["claude", "https://claude.ai/new?q="], ["chatgpt", "https://chatgpt.com/?q="]] as const) {
      const url = askUrl(app, prompt);
      expect(url.startsWith(start)).toBe(true);
      expect(new URL(url).searchParams.get("q")).toBe(prompt);
    }
  });
});

describe("prompts", () => {
  it("name the app and the item, and hold no figure of the lifter", () => {
    for (const prompt of [setPrompt("ID"), setPrompt("example"), testPrompt("ID", true), testPrompt("ID", false), ...[...questionsFor(overview(), true), ...questionsFor(overview(), false)].map((q) => q.prompt)]) {
      expect(prompt).toMatch(/^Use Second Attempt\b/);
      expect(prompt).not.toMatch(/\d/);
    }
    expect(setPrompt("a-1")).toContain("filmed set a-1.");
    expect(testPrompt("t-1", true)).toContain("test t-1.");
    expect(testPrompt("t-1", true)).not.toBe(testPrompt("t-1", false));
  });
});

describe("without a filmed set", () => {
  const asked = questionsFor(overview(), false);
  it("asks about the example, not about a set that does not exist", () => {
    expect(asked[0]!.prompt).toBe(setPrompt("example"));
    expect(asked.some((q) => q.prompt.includes("filmed set"))).toBe(false);
    expect(questionsFor(overview([connection("chatgpt")]), false)).toHaveLength(1);
  });
  it("asks what the instructions for the judges say", () => {
    expect(manual.replace(/\s+/g, " ")).toContain(`"${setPrompt("example")}"`);
  });
});

describe("where a question can go", () => {
  it("offers both apps while none is connected, and only the connected one after that", () => {
    expect(askApps(overview())).toEqual(["claude", "chatgpt"]);
    expect(askApps(overview([connection("chatgpt")]))).toEqual(["chatgpt"]);
  });
  it("asks about training only where training may be read", () => {
    expect(askApps(overview(), true)).toEqual(["claude"]);
    expect(askApps(overview([], { training_kinds: ["claude", "chatgpt", "other"] }), true)).toEqual(["claude", "chatgpt"]);
    expect(askApps(overview([connection("claude")]), true)).toEqual([]);
    expect(askApps(overview([connection("claude", true), connection("chatgpt")]), true)).toEqual(["claude"]);
  });
  it("offers no link when the apps cannot reach the server, but the text", () => {
    const local = overview([], { reachable: false });
    expect(askApps(local)).toEqual([]);
    expect(needsCopy(local)).toBe(true);
    expect(questionsFor(local, true)).toHaveLength(4);
    expect(needsCopy(overview([connection("claude")]))).toBe(false);
    expect(needsCopy(overview([connection("other")]))).toBe(true);
  });
  it("leaves out what no connected app could answer", () => {
    expect(questionsFor(overview([connection("chatgpt")]), true).some((q) => q.training)).toBe(false);
    expect(questionsFor(overview([connection("chatgpt")]), true)).toHaveLength(4);
    expect(questionsFor(overview([connection("claude", true)]), true).some((q) => q.training)).toBe(true);
    expect(questionsFor(overview([connection("other")], { reachable: false }), true).some((q) => q.training)).toBe(false);
    expect(questionsFor(overview([connection("other", true)], { reachable: false }), true).some((q) => q.training)).toBe(true);
  });
});

describe("what waits", () => {
  it("sorts by time, not by spelling, and leaves the input alone", () => {
    const items = [at("a", "2026-12-01T10:00:00Z"), at("c", "2026-12-01T12:30:00+01:00"), at("b", "2026-12-01T11:00:00Z")];
    expect(ids(newestFirst(items))).toEqual(["c", "b", "a"]);
    expect(ids(items)).toEqual(["a", "c", "b"]);
  });
  it("lists only what an AI app suggested and nobody decided on", () => {
    const day = "2026-12-01T00:00:00Z";
    const edits = [at("mine", day, { status: "pending" }), at("ai", day, { status: "pending", suggested_by: "Claude" }), at("done", day, { status: "applied", suggested_by: "Claude" })];
    const tests = [at("mine", day, { status: "proposed", suggested_by: null }), at("ai", day, { status: "proposed", suggested_by: "Claude" }), at("on", day, { status: "running", suggested_by: "Claude" })];
    expect(ids(suggestedEdits(edits as RoutineProposal[]))).toEqual(["ai"]);
    expect(ids(suggestedTests(tests as Experiment[]))).toEqual(["ai"]);
  });
  it("counts a note as new until one as recent was on screen", () => {
    const notes = [at("n", "2026-12-02T00:00:00Z")] as CoachNote[];
    expect(isUnseen(notes, null)).toBe(true);
    expect(isUnseen(notes, "2026-12-01T00:00:00Z")).toBe(true);
    expect(isUnseen(notes, "2026-12-02T00:00:00Z")).toBe(false);
    expect(isUnseen([], null)).toBe(false);
  });
});
