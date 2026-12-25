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

const SOURCE = { video: "Video", hevy: "Hevy log", model: "Model" } as const;

export function EvidenceList({ items }: { items: Evidence[] }) {
  if (!items.length) return <p className="quiet">No supporting evidence was attached.</p>;
  return (
    <ul className="evidence">
      {items.map((e, i) => {
        const [kind, ref] = e.ref?.split(/:(.*)/s) ?? [];
        return (
          <li key={i}>
            <span className="source">{SOURCE[e.source]}</span>
            <div>
              <p>{e.text}</p>
              {e.value && <MeasureText measure={e.value} />}
              {kind === "analysis" && ref && <Link href={`/film/${ref}`} className="small">Open the filmed set</Link>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function Limits({ items, title = "What this cannot tell you" }: { items: string[]; title?: string }) {
  if (!items.length) return null;
  return (
    <div className="limits">
      <h3>{title}</h3>
      <ul>{items.map((l) => <li key={l}>{l}</li>)}</ul>
    </div>
  );
}
