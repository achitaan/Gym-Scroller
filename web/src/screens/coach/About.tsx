import { api } from "@/api/client";
import { useResource } from "@/api/resource";
import type { CoachNote } from "@/contracts";
import { Link } from "@/ui";
import { AskButtons } from "./Ask";
import { setPrompt, testPrompt } from "./prompts";
import { Note, useKeepFocus } from "./Note";

function useNotes(about: (note: CoachNote) => boolean) {
  const ai = useResource("ai", api.ai).data;
  const notes = ai?.notes.filter(about) ?? [];
  return { ai, notes, heading: useKeepFocus(notes.length) };
}

const title = (notes: CoachNote[]) => (notes.length ? "What your AI wrote" : "Ask your own AI");

/** On the page of a filmed set, below the app's own explanation. */
export function AboutSet({ id, onRep }: { id: string; onRep: (rep: number) => void }) {
  const { ai, notes, heading } = useNotes((n) => n.analysis_id === id);
  if (!ai) return null;
  return (
    <section className="find-section">
      <h2 ref={heading} tabIndex={-1}>{title(notes)}</h2>
      <div className="stack-lg">
        {notes.length > 0 && <div className="notes">{notes.map((n) => <Note key={n.id} note={n} place="set" onRep={onRep} />)}</div>}
        {ai.connections.length > 0
          ? <AskButtons ai={ai} prompt={setPrompt(id)} about="about this set" />
          : <p className="muted">Connect your Claude or ChatGPT to question this finding. It reads what the camera measured and never sees the video. <Link href="/coach">See how</Link></p>}
      </div>
    </section>
  );
}

/** The same on the page of a test, for an app that may read tests. */
export function AboutTest({ id, finished }: { id: string; finished: boolean }) {
  const { ai, notes, heading } = useNotes((n) => n.experiment_id === id);
  const canAsk = ai?.connections.some((c) => c.shares_training);
  if (!ai || !(canAsk || notes.length)) return null;
  return (
    <section>
      <h2 ref={heading} tabIndex={-1}>{title(notes)}</h2>
      <div className="stack">
        {notes.length > 0 && <div className="notes">{notes.map((n) => <Note key={n.id} note={n} place="test" />)}</div>}
        {canAsk && <AskButtons ai={ai} prompt={testPrompt(id, finished)} training about="about this test" />}
      </div>
    </section>
  );
}

