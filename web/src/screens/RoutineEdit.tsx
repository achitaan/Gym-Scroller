import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { Experiment, RoutineProposal } from "@/contracts";
import { Button, Notice, Sheet, useToast, useUnits } from "@/ui";
import { plural } from "@/ui/words";
import { testQuestion, theApp } from "./coach/appName";
import { Suggested } from "./coach/Words";
import { diffRoutine, routineFor } from "./diff";
import { Loaded } from "./shared";

const isThere = (e: unknown) => e instanceof ApiError && e.code === "already_there";

/** What our server found odd about the loads, such as one that nothing in the log supports. Never folded away. */
export function Cautions({ items }: { items: string[] | undefined }) {
  if (!items?.length) return null;
  return <Notice tone="warn" title="Check this first">{items.map((text) => <p key={text}>{text}</p>)}</Notice>;
}

/** Choose a routine, see the exact edit, then decide. Nothing reaches Hevy before Apply. */
export function RoutineSheet({ open, onClose, experiment, onApplied }: { open: boolean; onClose: () => void; experiment: Experiment; onApplied: () => void }) {
  return (
    <Sheet open={open} onClose={onClose} title="Put it in my routine">
      <Flow experiment={experiment} onApplied={onApplied} onClose={onClose} />
    </Sheet>
  );
}

function Flow({ experiment, onApplied, onClose }: { experiment: Experiment; onApplied: () => void; onClose: () => void }) {
  const routines = useResource("routines", api.routines);
  const templates = useResource("templates", api.templates);
  const [picked, setPicked] = useState<string | null>(null);
  const trainsLift = new Set(templates.data?.filter((t) => t.lift === experiment.lift).map((t) => t.id));
  const there = new Set(experiment.applied_to?.map((a) => a.routine_id));
  const chosen = routineFor(routines.data ?? [], there, trainsLift, picked);
  const [proposal, setProposal] = useState<RoutineProposal | null>(null);
  const propose = useAction(async (routineId: string) => {
    try {
      setProposal(await api.propose({ routine_id: routineId, changes: experiment.changes ?? [], reason: testQuestion(experiment), experiment_id: experiment.id }));
      invalidate("proposals");
    } catch (e) {
      setProposal(null);                                          // back to the list, where the reason shows
      if (isThere(e)) invalidate("experiments", "routines");      // put there in another tab
      throw e;
    }
  });
  if (proposal) {
    return <ProposalReview proposal={proposal} onDone={(status) => (status === "applied" ? onApplied() : onClose())} onRefresh={() => void propose.run(proposal.routine_id)} />;
  }
  return (
    <Loaded from={routines} label="Your routines">
      {(xs) => xs.length === 0 ? (
        <Notice title="You have no routines in Hevy">Create a routine in the Hevy app, sync, and come back. You can also follow the test by hand: log the sets as described and they count the same way.</Notice>
      ) : (
        <div className="stack">
          <p className="muted">Pick the routine to edit. You will see the exact change before anything is written.</p>
          <fieldset className="pick">
            <legend className="visually-hidden">Routine</legend>
            {xs.map((r) => (
              <label key={r.id}>
                <input type="radio" name="routine" checked={chosen === r.id} disabled={there.has(r.id)} onChange={() => setPicked(r.id)} />
                <span><strong>{r.title}</strong><span className="quiet">{there.has(r.id) ? "Has this change already" : r.exercises.map((e) => e.title).slice(0, 3).join(", ") || "Empty"}{!there.has(r.id) && r.exercises.length > 3 && ` and ${r.exercises.length - 3} more`}</span></span>
              </label>
            ))}
          </fieldset>
          {propose.error && (isThere(propose.error)
            ? <Notice title="Nothing to add">{propose.error.message}</Notice>
            : <Notice tone="error" title="This edit does not fit that routine">{propose.error.message}</Notice>)}
          {xs.every((r) => there.has(r.id)) && <p className="muted">Every routine you have in Hevy has this change already.</p>}
          <Button block disabled={!chosen} busy={propose.busy} onClick={() => chosen && void propose.run(chosen)}>Show me the change</Button>
        </div>
      )}
    </Loaded>
  );
}

export function ProposalReview({ proposal, onDone, onRefresh }: { proposal: RoutineProposal; onDone?: (s: RoutineProposal["status"]) => void; onRefresh?: () => void }) {
  const { weight } = useUnits();
  const toast = useToast();
  const [stale, setStale] = useState(proposal.status === "stale");
  const [there, setThere] = useState<string | null>(null);
  const decide = useAction(async (kind: "apply" | "reject") => {
    try {
      const p = kind === "apply" ? await api.applyProposal(proposal.id) : await api.rejectProposal(proposal.id);
      if (p.status === "stale") return setStale(true);
      invalidate("proposals", "routines", "experiments", "coach");
      toast(p.status === "applied" ? (p.is_demo ? "Applied to the demo routine. Nothing was sent to Hevy." : "Written to your Hevy routine.") : "Your routine stays as it is.");
      onDone?.(p.status);
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      if (e.code === "stale") return setStale(true);
      if (!isThere(e)) throw e;
      setThere(e.message);
      invalidate("experiments", "routines");
    }
  });
  const heading = useRef<HTMLHeadingElement>(null);
  const inSheet = !!onDone;
  useEffect(() => { if (inSheet) heading.current?.focus(); }, [inSheet, proposal.id]); // the button that led here is gone
  const { blocks, unchanged } = diffRoutine(proposal.before, proposal.after, weight);
  return (
    <div className="proposal">
      <h3 ref={heading} tabIndex={-1}>{proposal.routine_title}</h3>
      {proposal.suggested_by
        ? <Suggested by={proposal.suggested_by} reason={proposal.reason} />
        : <p className="muted small">{proposal.reason}</p>}
      <div className="diff" role="group" aria-label="Changes to the routine">
        {blocks.length === 0 && <p className="muted">This edit leaves the routine as it is.</p>}
        {blocks.map((b, i) => (
          <div key={i}>
            <h4>{b.title}{b.status !== "changed" && <span className="quiet"> {b.status === "added" ? "new exercise" : "taken out"}</span>}</h4>
            <ul>{b.lines.map((l, j) => (
              <li key={j} className={l.kind}>
                <span aria-hidden="true">{l.kind === "added" ? "+" : l.kind === "removed" ? "−" : ""}</span>
                {l.kind !== "same" && <span className="visually-hidden">{l.kind === "added" ? "Added: " : "Removed: "}</span>}
                {l.text}
              </li>
            ))}</ul>
          </div>
        ))}
        {unchanged > 0 && <p className="quiet">{plural(unchanged, "other exercise")} not touched.</p>}
      </div>
      {(proposal.changes ?? []).length > 0 && (
        <details className="why">
          <summary><span>{proposal.suggested_by ? `What ${theApp(proposal.suggested_by)} says about each edit` : "Reason for each edit"}</span></summary>
          <ul className={proposal.suggested_by ? "bullets by" : "bullets"}>{proposal.changes.map((c, i) => <li key={i}>{c.rationale}</li>)}</ul>
        </details>
      )}
      {there ? <Notice title="Nothing to add">{there}</Notice> : stale ? (
        <Notice tone="warn" title="This routine changed in Hevy" actions={onRefresh && <Button size="sm" onClick={() => { setStale(false); onRefresh(); }}>Work out the change again</Button>}>
          It was edited after this change was prepared, so nothing was written. {onRefresh ? "" : proposal.suggested_by ? "Ask for the edit again to see an up to date one." : "Open the test and put it in your routine again to see an up to date edit."}
        </Notice>
      ) : (
        <>
          <Cautions items={proposal.cautions} />
          <div className="decide">
            <Button busy={decide.busy} onClick={() => void decide.run("apply")}>{proposal.is_demo ? "Apply to demo routine" : "Apply to Hevy"}</Button>
            <Button variant="secondary" waiting={decide.busy} onClick={() => void decide.run("reject")}>Keep as is</Button>
          </div>
        </>
      )}
      {decide.error && <Notice tone="error" title="Nothing was written">{decide.error.message}</Notice>}
    </div>
  );
}
