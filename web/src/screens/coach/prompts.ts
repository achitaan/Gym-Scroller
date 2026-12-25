import type { AiOverview, CoachNote, Experiment, RoutineProposal } from "@/contracts";
import { EXAMPLE } from "../film/example";

export type App = "claude" | "chatgpt";
export const APPS: App[] = ["claude", "chatgpt"];
export const APP_NAME: Record<App, string> = { claude: "Claude", chatgpt: "ChatGPT" };

/** Opens Claude's own dialog with the name and address filled in. Documented by Anthropic. */
export const claudeConnectUrl = (serverUrl: string) =>
  `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=${encodeURIComponent("Second Attempt")}&connectorUrl=${encodeURIComponent(serverUrl)}`;

/** Neither app documents `q`, so the question is always copied as well. */
export const askUrl = (app: App, prompt: string) => `${app === "claude" ? "https://claude.ai/new" : "https://chatgpt.com/"}?q=${encodeURIComponent(prompt)}`;

export interface Question { title: string; prompt: string; training?: boolean }

/** docs/TESTING.md tells the judges to ask this, word for word. A test compares the two. */
const EXAMPLE_QUESTION: Question = {
  title: "Question the example set",
  prompt: `Use Second Attempt and open the set called ${EXAMPLE}. Why did the last rep fail? Argue against the app's explanation, then leave me a note.`,
};

/** The text ends up in the address bar, so it may name a set or a test by id and holds nothing else about the lifter. */
export const setPrompt = (id: string) => (id === EXAMPLE ? EXAMPLE_QUESTION.prompt
  : `Use Second Attempt and open my filmed set ${id}. What most likely stopped the bar, what speaks against that, and what would you check next? Quote the measured figures you rely on.`);
export const testPrompt = (id: string, finished: boolean) =>
  `Use Second Attempt and open my test ${id}. ${finished
    ? "Does the result back the change, what else could explain it, and what would you do next?"
    : "Is it a fair test of the idea, and what could spoil the result?"} Quote the figures you rely on.`;

const MEET: Question = { title: "What do I open with?", training: true, prompt: "Use Second Attempt and plan my next meet. Which openers would you pick, and what do I do if I miss one?" };
/** In order of use. Those that need training are left out for an app that may only read filmed sets. */
const QUESTIONS: Question[] = [
  { title: "Why did my last set slow down?", prompt: "Use Second Attempt and open my latest filmed set. Why did the bar slow down, rep by rep, and how sure can you be from one clip?" },
  { title: "Argue against the finding", prompt: "Use Second Attempt and open my latest filmed set. Take the best supported explanation and argue against it with the measured figures only. Then leave a note with the point that matters most." },
  { title: "What should I test next?", prompt: "Use Second Attempt and suggest one test from my latest filmed set. Tell me first why you chose it and which result would prove you wrong." },
  MEET,
  { title: "What changed between my sets?", prompt: "Use Second Attempt and compare my filmed sets of the same lift. Where did the bar slow down in each, and is the difference larger than the measurement error?" },
];

/** The apps a question can go to: the connected ones, or both when none is. None at all when they cannot reach the server. */
export function askApps(ai: AiOverview, training = false): App[] {
  if (!ai.reachable) return [];
  const connected = APPS.filter((app) => ai.connections.some((c) => c.kind === app));
  if (!connected.length) return APPS.filter((app) => !training || ai.training_kinds.includes(app));
  return connected.filter((app) => !training || ai.connections.some((c) => c.kind === app && c.shares_training));
}

/** Another program has no address to open, so its user needs the text itself. */
export const needsCopy = (ai: AiOverview) => !ai.reachable || ai.connections.some((c) => c.kind === "other");

/** Without a filmed set of one's own there is only the example to talk about. */
export function questionsFor(ai: AiOverview, filmed: boolean, limit = 4): Question[] {
  const copy = !ai.connections.length || ai.connections.some((c) => c.kind === "other" && c.shares_training);
  return (filmed ? QUESTIONS : [EXAMPLE_QUESTION, MEET]).filter((q) => askApps(ai, q.training).length > 0 || (needsCopy(ai) && (!q.training || copy))).slice(0, limit);
}

const newest = (a: { created_at: string }, b: { created_at: string }) => Date.parse(b.created_at) - Date.parse(a.created_at);
export const newestFirst = <T extends { created_at: string }>(items: T[]) => [...items].sort(newest);

/** What an AI app suggested and the lifter has not decided on. */
export const suggestedEdits = (proposals: RoutineProposal[]) => newestFirst(proposals.filter((p) => p.suggested_by && p.status === "pending"));
export const suggestedTests = (tests: Experiment[]) => newestFirst(tests.filter((e) => e.suggested_by && e.status === "proposed"));

const SEEN = "sa:notes-seen";
/** Which notes were on screen is a matter of this browser, so it stays here. */
export const isUnseen = (notes: CoachNote[], seen: string | null) => notes.some((n) => !seen || Date.parse(n.created_at) > Date.parse(seen));
export function notesSeen(): string | null {
  try { return localStorage.getItem(SEEN); } catch { return null; }
}
export function markNotesSeen(notes: CoachNote[]) {
  const last = newestFirst(notes)[0];
  if (last) try { localStorage.setItem(SEEN, last.created_at); } catch { /* storage blocked: the note keeps counting as new */ }
}
