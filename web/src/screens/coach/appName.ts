import type { AiConnection, Caller, Experiment } from "@/contracts";
import { APP_NAME } from "./prompts";

type Kind = AiConnection["kind"];
const REAL = Object.values(APP_NAME);
const MARKS = /["“”„‟«»″‶❝❞〝〞〟＂]/g;

/** Words that are not ours, inside a sentence of ours. A mark within them must not end the quotation early. */
export const quoted = (text: string) => `“${text.replace(MARKS, "'")}”`;

/**
 * Any other app chose its name itself. It can be ours, or a sentence, so it never stands in our text without quotation
 * marks. A suggestion carries the name alone: the server adds the address to one it does not know, so a bare "Claude" is Claude.
 */
const real = (name: string, kind?: Kind) => (kind === "other" ? undefined : kind ? APP_NAME[kind] : REAL.find((r) => r === name));

/** For a list or a heading that already says what it lists. */
export const appLabel = (name: string, kind?: Kind) => real(name, kind) ?? quoted(name);

/** For a sentence. */
export const theApp = (name: string, kind?: Kind, start = false) => real(name, kind) ?? `${start ? "The" : "the"} connected app ${quoted(name)}`;

/** Of a caller only the id says that we do not know the app. */
export const callerApp = (c: Caller, start: boolean) => (c.name ? theApp(c.name, c.id?.startsWith("client:") ? "other" : undefined, start) : start ? "Your AI" : "your AI");

/** An app that suggested a change of its own also worded the end of the question. */
export function testQuestion(e: Pick<Experiment, "question" | "suggested_by" | "intervention">): string {
  const end = `${e.intervention.label}?`;
  return e.suggested_by && e.question.endsWith(`: ${end}`) ? `${e.question.slice(0, -end.length)}${quoted(e.intervention.label)}?` : e.question;
}
