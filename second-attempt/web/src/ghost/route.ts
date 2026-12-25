import { useSyncExternalStore } from "react";
import type { ComparisonKind, CompareRequest, RepRef, SyncMode } from "./contracts.gen";

export type Route =
  | { page: "library" }
  | { page: "choose"; subject: RepRef }
  | { page: "compare"; request: CompareRequest }
  | { page: "correct"; id: string };

const ref = (s: string): RepRef | null => {
  const k = s.lastIndexOf("."), rep = Number(s.slice(k + 1));
  return k > 0 && Number.isInteger(rep) && rep > 0 ? { recording_id: decodeURIComponent(s.slice(0, k)), rep } : null;
};
const str = (r: RepRef) => `${encodeURIComponent(r.recording_id)}.${r.rep}`;
const KINDS = ["vs_pr", "success_vs_fail", "first_vs_last", "same_load", "technique", "vs_reference"];
const MODES = ["real_time", "position", "phase", "reference_band"];

export function parse(hash: string): Route {
  const [root, page, a, b, c, d] = hash.replace(/^#/, "").split("/");
  if (root !== "ghost") return { page: "library" };
  const s = a ? ref(a) : null;
  if (page === "correct" && a) return { page: "correct", id: decodeURIComponent(a) };
  if (page === "choose" && s) return { page: "choose", subject: s };
  if (page === "compare" && s && b && c && d && KINDS.includes(b) && MODES.includes(c)) {
    const refs = d.split(",").flatMap((x) => ref(x) ?? []);
    const [first, ...rest] = refs;
    if (first) return { page: "compare", request: { subject: s, kind: b as ComparisonKind, mode: c as SyncMode, references: [first, ...rest] } };
  }
  return { page: "library" };
}
export function format(r: Route): string {
  if (r.page === "correct") return `#ghost/correct/${encodeURIComponent(r.id)}`;
  if (r.page === "choose") return `#ghost/choose/${str(r.subject)}`;
  if (r.page === "compare") return `#ghost/compare/${str(r.request.subject)}/${r.request.kind}/${r.request.mode}/${r.request.references.map(str).join(",")}`;
  return "#ghost";
}
const EV = "gm:route";
export function go(r: Route, replace = false) {
  history[replace ? "replaceState" : "pushState"](history.state, "", format(r));
  window.dispatchEvent(new Event(EV));
  if (!replace) window.scrollTo(0, 0);
}
const sub = (f: () => void) => {
  const evs = [EV, "hashchange", "popstate"];
  evs.forEach((e) => window.addEventListener(e, f));
  return () => evs.forEach((e) => window.removeEventListener(e, f));
};
export const useHash = () => useSyncExternalStore(sub, () => location.hash, () => "");
