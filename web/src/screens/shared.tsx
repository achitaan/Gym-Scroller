import type { ReactNode } from "react";
import type { ApiError } from "@/api/client";
import type { Evidence } from "@/contracts";
import { Button, Link, MeasureText, Notice, Skeleton } from "@/ui";

/** Keeps stale content on screen while refetching; only the first load shows a skeleton. */
export function Loaded<T>({ from, label, rows = 3, children }: {
  from: { data?: T; error?: ApiError; loading: boolean; reload: () => void }; label: string; rows?: number; children: (data: T) => ReactNode;
}) {
  if (from.data !== undefined) return <>{children(from.data)}</>;
  if (from.error) {
    return <Notice tone="error" title={`${label} could not be loaded`} actions={<Button size="sm" variant="secondary" onClick={from.reload}>Try again</Button>}>{from.error.message}</Notice>;
  }
  return (
    <div className="stack" role="status" aria-label={`Loading ${label.toLowerCase()}`}>
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} height={i === 0 ? 40 : 20} width={i === 0 ? "70%" : `${92 - i * 11}%`} />)}
    </div>
  );
}

const SOURCE = { video: "Video", hevy: "Hevy log", model: "Estimate" } as const;

const LINKS: Record<string, { at: string; label: string }> = { analysis: { at: "/film", label: "Open the filmed set" }, test: { at: "/tests", label: "Open the test" } };

/** `onRep` is given on the page of the filmed set, where a rep can be shown at once. `linked` lists refs the page links to already.
 * `cited` numbers the rows for a text that points at them, and marks the one the reader asked for. */
export function EvidenceList({ items, onRep, linked = [], cited }: {
  items: Evidence[]; onRep?: (rep: number) => void; linked?: string[]; cited?: { id: string; lit: number | null };
}) {
  if (!items.length) return <p className="quiet">No supporting evidence was attached.</p>;
  return (
    <ul className="evidence">
      {items.map((e, i) => {
        const [kind = "", ref] = e.ref?.split(/:(.*)/s) ?? [];
        const link = ref && !linked.includes(e.ref!) ? LINKS[kind] : undefined;
        return (
          <li key={i} {...(cited && { id: `${cited.id}-${i + 1}`, tabIndex: -1, className: cited.lit === i + 1 ? "lit" : undefined })}>
            <span className="source">{cited && <b>{i + 1}</b>}{SOURCE[e.source]}</span>
            <div>
              <p>{e.text}</p>
              {e.value && <MeasureText measure={e.value} />}
              {onRep && kind === "rep" && ref && <button type="button" className="link-btn" onClick={() => onRep(Number(ref))}>See rep {ref}</button>}
              {link && <Link href={`${link.at}/${encodeURIComponent(ref!)}`} className="small">{link.label}</Link>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** `as`: one level below the heading it stands under. */
export function Limits({ items, title = "What this cannot tell you", as: Heading = "h3" }: { items: string[]; title?: string; as?: "h2" | "h3" }) {
  if (!items.length) return null;
  return (
    <div className="limits">
      <Heading>{title}</Heading>
      <ul>{items.map((l) => <li key={l}>{l}</li>)}</ul>
    </div>
  );
}
