import { useEffect, useId, useRef, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction } from "@/api/resource";
import type { CoachNote } from "@/contracts";
import { Button, Link, useToast, useUnits } from "@/ui";
import { ago } from "@/ui/dates";
import { LIFT_NAME } from "@/ui/words";
import { EvidenceList } from "../shared";
import { EXAMPLE } from "../film/example";
import { Words } from "./Words";
import { inPlainText, origin, partsOf } from "./noteText";

/** When an item leaves a list its buttons go with it, so focus moves to `heading`, or to the page heading if that left too. */
export function useKeepFocus(count: number) {
  const heading = useRef<HTMLHeadingElement>(null);
  const before = useRef(count);
  useEffect(() => {
    if (count < before.current) (heading.current ?? document.querySelector<HTMLElement>("#main h1"))?.focus({ preventScroll: true });
    before.current = count;
  }, [count]);
  return heading;
}

/**
 * Words by the user's AI app. They are set as a quotation and signed, so nobody takes them for a finding of this app.
 * React puts them in as text: no markup, no links. The figures, in the text and below it, were read from the user's own
 * data by the server.
 */
export function Note({ note, onRep, place = "coach" }: { note: CoachNote; onRep?: (rep: number) => void; place?: "coach" | "set" | "test" }) {
  const toast = useToast();
  const [asking, setAsking] = useState<"no" | "yes" | "kept">("no");
  const remove = useAction(async () => {
    await api.deleteNote(note.id);
    invalidate("ai");
    toast("Note deleted.");
  });
  useEffect(() => { if (remove.error) toast(remove.error.message, "error"); }, [remove.error, toast]);
  const { measure } = useUnits();
  const title = inPlainText(note.title, note.evidence, measure);
  const id = useId();
  const [lit, setLit] = useState<number | null>(null);
  const cited = partsOf(note.body).some((part) => typeof part === "number");
  const show = (n: number) => {
    setLit(n);
    const rep = /^rep:(\d+)$/.exec(note.evidence[n - 1]?.ref ?? "")?.[1];
    if (onRep && rep) onRep(Number(rep));
    else document.getElementById(`${id}-${n}`)?.focus();
  };
  return (
    <article className="note">
      <p className="quiet">{origin(note)}</p>
      <blockquote>
        <h3 dir="auto">{title}</h3>
        <p dir="auto"><Words text={note.body} evidence={note.evidence} onFigure={show} /></p>
      </blockquote>
      {note.evidence.length > 0 && <EvidenceList items={note.evidence} onRep={onRep} cited={cited ? { id, lit } : undefined} linked={[`analysis:${note.analysis_id}`, `test:${note.experiment_id}`]} />}
      <p className="quiet">Written {ago(note.created_at)}{note.lift && place === "coach" && note.analysis_id !== EXAMPLE && `, about your ${LIFT_NAME[note.lift].toLowerCase()}`}.</p>
      <div className="row">
        {place !== "set" && note.analysis_id && <Link href={`/film/${encodeURIComponent(note.analysis_id)}`} className="note-link">{note.analysis_id === EXAMPLE ? "Open the example set" : "Open the filmed set"}</Link>}
        {place !== "test" && note.experiment_id && <Link href={`/tests/${encodeURIComponent(note.experiment_id)}`} className="note-link">Open the test</Link>}
        {asking === "yes" ? (
          <>
            <Button size="sm" variant="danger" busy={remove.busy} onClick={() => void remove.run()}>Yes, delete it</Button>
            <Button size="sm" variant="quiet" autoFocus onClick={() => setAsking("kept")}>Keep it</Button>
          </>
        ) : (
          <Button size="sm" variant="quiet" autoFocus={asking === "kept"} onClick={() => setAsking("yes")}>Delete<span className="visually-hidden"> the note {title}</span></Button>
        )}
      </div>
    </article>
  );
}
