import type { CoachNote, Evidence } from "@/contracts";
import type { ShownMeasure } from "@/ui/units";
import { EXAMPLE } from "../film/example";
import { theApp } from "./appName";

/**
 * An AI app may not type a figure. It writes {1} for the first piece of evidence, {2} for the second, and the app puts in
 * what was measured. Everything else in its text stays as it is.
 */
export const NOT_AVAILABLE = "[not available]";
const MARKER = /\{(\d+)\}/;

/** Text as strings, markers as the number of the evidence, counted from 1. */
export const partsOf = (text: string): (string | number)[] =>
  text.split(MARKER).map((part, i) => (i % 2 ? Number(part) : part)).filter((part) => part !== "");

type Format = (m: NonNullable<Evidence["value"]>) => ShownMeasure | null;

export function figure(n: number, evidence: Evidence[], format: Format): ShownMeasure | null {
  const value = evidence[n - 1]?.value;
  return value ? format(value) : null;
}

/** For a place without room for the evidence, such as a title on Today. */
export const inPlainText = (text: string, evidence: Evidence[], format: Format) =>
  partsOf(text).map((part) => {
    if (typeof part === "string") return part;
    const shown = figure(part, evidence, format);
    return shown ? `${shown.value} ${shown.unit}` : NOT_AVAILABLE;
  }).join("");

/** Who wrote what. "Films" only when nothing came from the log. An app we do not know could ask for a password in our name. */
export function origin({ author, author_kind, evidence, analysis_id }: Pick<CoachNote, "author" | "author_kind" | "evidence" | "analysis_id">): string {
  const from = analysis_id === EXAMPLE && evidence.length ? "Figures from the synthetic example, not from you." : !evidence.length ? "It names no figure from your data." : evidence.every((e) => e.source === "video") ? "Figures from your films." : "Figures from your data.";
  return `Words by ${theApp(author, author_kind)}, not checked by us. ${from}${author_kind === "other" ? " We never ask for a password, and it does not need one." : ""}`;
}
