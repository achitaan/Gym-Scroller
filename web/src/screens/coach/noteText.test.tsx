import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import type { Evidence } from "@/contracts";
import { formatMeasure, setUnitSystem } from "@/ui/units";
import { Words } from "./Words";
import { inPlainText, origin, partsOf } from "./noteText";

const evidence: Evidence[] = [
  { text: "Rep 4 stopped on the way up.", source: "video", ref: "rep:4", value: { value: 39.43, unit: "%", sigma: 2, basis: "measured" } },
  { text: "Estimated squat max now", source: "hevy", value: { value: 170.9, unit: "kg", sigma: 3.6, basis: "estimated" } },
  { text: "Rep 4 was missed", source: "video", ref: "rep:4" },
  { text: "Hip below knee, rep 4", source: "video", value: { value: null, unit: "m", basis: "unavailable", reason: "The knee was hidden." } },
];
const html = (text: string) => renderToStaticMarkup(<Words text={text} evidence={evidence} onFigure={() => undefined} />);
const bare = (markup: string) => markup.replace(/<[^>]+>/g, "");
const heard = (text: string) => bare(html(text));
const seen = (text: string) => bare(html(text).replace(/<span class="visually-hidden">.*?<\/span>/g, ""));
afterEach(() => setUnitSystem("metric"));

describe("the words of an AI app", () => {
  it("puts the measured value and the number of its row where the marker was", () => {
    expect(seen("It stopped at {1}.")).toBe("It stopped at 39%1.");
    expect(heard("{1}")).toBe("39%, figure 1: Rep 4 stopped on the way up.");
  });
  it("shows a weight in the unit of the reader", () => {
    expect(seen("Your max is {2}.")).toBe("Your max is 170.9kg2.");
    setUnitSystem("imperial");
    expect(seen("Your max is {2}.")).toBe("Your max is 377lb2.");
  });
  it("says so when there is no value: a row without one, one that was not measured, no such row", () => {
    expect(seen("{3} {4} {5} {0}")).toBe("[not available] [not available] [not available] [not available]");
    expect(html("{3}{4}{5}{0}")).not.toContain("<button");
  });
  it("reads nothing but the markers", () => {
    expect(seen("a {x} {1.5} {} { 1 }\n\nb")).toBe("a {x} {1.5} {} { 1 }\n\nb");
    expect(html("<b>{1}</b> [x](https://a.b) **c**")).toMatch(/^&lt;b&gt;<button.*<\/button>&lt;\/b&gt; \[x\]\(https:\/\/a\.b\) \*\*c\*\*$/);
  });
  it("keeps the order, and one marker can be used twice", () => {
    expect(partsOf("{2}{1} and {2}")).toEqual([2, 1, " and ", 2]);
    expect(partsOf("")).toEqual([]);
  });
  it("leaves no marker in a title", () => {
    expect(inPlainText("Stuck at {1}, not {9}", evidence, (m) => formatMeasure(m, "metric"))).toBe("Stuck at 39 %, not [not available]");
  });
  it("says who wrote what", () => {
    const by = (evidence: Evidence[]) => origin({ author: "Claude", author_kind: "claude", evidence });
    expect(by([evidence[0]!])).toBe("Words by Claude, not checked by us. Figures from your films.");
    expect(by(evidence)).toBe("Words by Claude, not checked by us. Figures from your data.");
    expect(by([])).toContain("no figure");
  });
  it("says of an app we do not know that it is one, and that it needs no password", () => {
    expect(origin({ author: "Claude", author_kind: "claude", analysis_id: "example", evidence: [{ text: "", source: "video" } as Evidence] })).toContain("not from you");
    expect(origin({ author: "Second Attempt", author_kind: "other", evidence: [] })).toBe(
      "Words by the connected app “Second Attempt”, not checked by us. It names no figure from your data. We never ask for a password, and it does not need one.");
  });
});
