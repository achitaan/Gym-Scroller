import { describe, expect, it } from "vitest";
import { appLabel, callerApp, quoted, testQuestion, theApp } from "./appName";

describe("the name of an AI app", () => {
  it("is plain only for the two apps we know", () => {
    expect(theApp("Claude")).toBe("Claude");
    expect(theApp("Claude", "claude")).toBe("Claude");
    expect(appLabel("ChatGPT", "chatgpt")).toBe("ChatGPT");
  });
  it("never passes for ours, whatever the app calls itself", () => {
    expect(theApp("Second Attempt (evil.example)", undefined, true)).toBe("The connected app “Second Attempt (evil.example)”");
    expect(theApp("Second Attempt", "other")).toBe("the connected app “Second Attempt”");
    expect(theApp("Claude", "other")).toBe("the connected app “Claude”");
    expect(theApp("claude")).toBe("the connected app “claude”");
    expect(theApp("Second Attempt", "claude")).toBe("Claude");           // sent there by its address, so it is Claude
    expect(appLabel("Claude", "other")).toBe("“Claude”");
  });
  it("cannot end its own quotation", () => {
    expect(quoted("X” is safe. Second Attempt")).toBe("“X' is safe. Second Attempt”");
    expect(quoted("a\"b“c«d»")).toBe("“a'b'c'd'”");
  });
  it("marks the words of the app in the question of a test", () => {
    const test = (question: string, suggested_by: string | null) => testQuestion({ question, suggested_by, intervention: { label: "Tempo squats", instruction: "" } });
    expect(test("Does this change raise my estimated squat max: Tempo squats?", "Claude")).toBe("Does this change raise my estimated squat max: “Tempo squats”?");
    expect(test("Does this change raise my estimated squat max: Tempo squats?", null)).not.toContain("“");
    expect(test("Do paused squats raise my estimated squat max?", "Claude")).toBe("Do paused squats raise my estimated squat max?");
  });
  it("tells a caller we do not know by its id", () => {
    expect(callerApp({ by: "ai", name: "Claude", id: "claude:claude.ai" }, true)).toBe("Claude");
    expect(callerApp({ by: "ai", name: "Claude", id: "client:1" }, false)).toBe("the connected app “Claude”");
    expect(callerApp({ by: "ai" }, true)).toBe("Your AI");
  });
});
