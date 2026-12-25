import { type ReactNode, useEffect, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { AiConnection, AiOverview, CoachNote, Experiment, RoutineProposal } from "@/contracts";
import { Button, ButtonLink, Notice, Page, Sheet, useToast } from "@/ui";
import { ago } from "@/ui/dates";
import { useSession } from "@/ui/session";
import { LIFT_NAME, plural } from "@/ui/words";
import { AskButtons, useCopy } from "./coach/Ask";
import { appLabel, testQuestion, theApp } from "./coach/appName";
import { claudeConnectUrl, markNotesSeen, newestFirst, questionsFor, suggestedEdits, suggestedTests } from "./coach/prompts";
import { Note, useKeepFocus } from "./coach/Note";
import { Suggested } from "./coach/Words";
import { ProposalReview } from "./RoutineEdit";
import { Loaded } from "./shared";

export function CoachScreen() {
  const ai = useResource("ai", api.ai);
  useEffect(() => {
    // The AI writes while the lifter is in another tab, so look again when they come back.
    const again = () => { if (document.visibilityState === "visible") invalidate("ai", "proposals", "experiments"); };
    document.addEventListener("visibilitychange", again);
    return () => document.removeEventListener("visibilitychange", again);
  }, []);
  return (
    <Page title={ai.data ? undefined : "Coach"}>
      <Loaded from={ai} label="Your coach" rows={5}>{(a) => <Coach ai={a} />}</Loaded>
    </Page>
  );
}

function Coach({ ai }: { ai: AiOverview }) {
  const connected = ai.connections.length > 0;
  useEffect(() => markNotesSeen(ai.notes), [ai.notes]);
  const side = (
    <div className="coach-side">
      {connected && <Connections items={ai.connections} />}
      <Sees ai={ai} />
      {connected && <details className="why"><summary><span>Connect another app</span></summary><Connect ai={ai} /></details>}
    </div>
  );
  return (
    <div className="coach">
      {connected ? (
        <header className="coach-head">
          <h1>Coach</h1>
          <p className="lede">Your own AI reads what the camera saw and answers in its own app. What it writes down lands here. Nothing it suggests happens until you say so.</p>
        </header>
      ) : (
        <>
          <header className="coach-head">
            <h1 className="hero">Your Claude or ChatGPT, coached by what the camera saw</h1>
            <p className="lede">Your AI reads the bar speeds and explanations from your filmed sets. Ask it why a rep failed and argue with the answer. It can leave a note here or suggest a change, and only you can apply one.</p>
          </header>
          <Connect ai={ai} />
          {side}
        </>
      )}
      <div className="coach-main">
        <Decisions />
        <Notes items={newestFirst(ai.notes)} connected={connected} />
        <Questions ai={ai} filmed={ai.filmed_sets > 0} />
      </div>
      {connected && side}
    </div>
  );
}

function Decisions() {
  const proposals = useResource("proposals", api.proposals);
  const tests = useResource("experiments", api.experiments);
  const [edits, drafts] = [suggestedEdits(proposals.data ?? []), suggestedTests(tests.data ?? [])];
  const heading = useKeepFocus(edits.length + drafts.length);
  if (!edits.length && !drafts.length) return null;
  return (
    <section className="coach-decide">
      <h2 ref={heading} tabIndex={-1}>Waiting for your decision</h2>
      {edits.map((p: RoutineProposal) => <ProposalReview key={p.id} proposal={p} />)}
      {drafts.map((e) => <SuggestedTest key={e.id} e={e} />)}
    </section>
  );
}

function SuggestedTest({ e }: { e: Experiment }) {
  const toast = useToast();
  const dismiss = useAction(async () => {
    await api.abandonExperiment(e.id);
    invalidate("experiments", "coach");
    toast("Test dismissed. It stays under Finished in Tests.");
  });
  return (
    <article className="suggested">
      <h3>{testQuestion(e)}</h3>
      <Suggested by={e.suggested_by!} reason={e.suggested_reason} />
      <p className="muted small">{LIFT_NAME[e.lift]}. {plural(e.sessions_per_arm, "session")} with the change. {e.takes}</p>
      <div className="decide">
        <ButtonLink href={`/tests/${encodeURIComponent(e.id)}`}>Look at the test</ButtonLink>
        <Button variant="secondary" busy={dismiss.busy} onClick={() => void dismiss.run()}>Dismiss</Button>
      </div>
      {dismiss.error && <Notice tone="error">{dismiss.error.message}</Notice>}
    </article>
  );
}

const FIRST_NOTES = 5;
function Notes({ items, connected }: { items: CoachNote[]; connected: boolean }) {
  const [all, setAll] = useState(false);
  const heading = useKeepFocus(items.length);
  if (!items.length && !connected) return null;
  return (
    <section>
      <h2 ref={heading} tabIndex={-1}>Notes</h2>
      {items.length > 0 ? (
        <div className="notes">{(all ? items : items.slice(0, FIRST_NOTES)).map((n) => <Note key={n.id} note={n} />)}</div>
      ) : <p className="muted">None yet. Ask your AI to leave a note in Second Attempt, and it appears here with the figures it rests on.</p>}
      {!all && items.length > FIRST_NOTES && <Button size="sm" variant="secondary" onClick={() => setAll(true)}>Show all {items.length}</Button>}
    </section>
  );
}

function Questions({ ai, filmed }: { ai: AiOverview; filmed: boolean }) {
  const items = questionsFor(ai, filmed);
  if (!items.length) return null;
  return (
    <section>
      <h2>Questions to ask</h2>
      <ul className="questions">
        {items.map((q) => (
          <li key={q.title}>
            <h3>{q.title}</h3>
            <p className="muted small">{q.prompt}</p>
            <AskButtons ai={ai} prompt={q.prompt} training={q.training} title={q.title} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function Address({ url }: { url: string }) {
  const copy = useCopy();
  return (
    <div className="address">
      <code>{url}</code>
      <Button size="sm" variant="secondary" onClick={() => copy(url, "Address copied.")}>Copy<span className="visually-hidden"> the address</span></Button>
    </div>
  );
}

function Connect({ ai }: { ai: AiOverview }) {
  if (!ai.reachable) {
    return (
      <div className="connect-off">
        <Notice tone="warn" title="Claude and ChatGPT cannot reach this server">
          They connect from their own servers, and this one has no public https address. Whoever runs it has to put it online first.
        </Notice>
        <p className="muted">An AI program on the computer that runs this server can connect now, with this address:</p>
        <Address url={ai.server_url} />
      </div>
    );
  }
  return (
    <div className="connect">
      <section>
        <h2>Claude</h2>
        <p className="muted">Claude opens with the name and the address filled in. Confirm them, then press Connect. You come back here once, to choose what it sees.</p>
        <p><a className="btn btn-primary" href={claudeConnectUrl(ai.server_url)} target="_blank" rel="noopener noreferrer"><span>Connect Claude<span className="visually-hidden"> (opens a new tab)</span></span></a></p>
        <p className="quiet">The free plan allows one custom connector.</p>
      </section>
      <section>
        <h2>ChatGPT</h2>
        <p className="muted">ChatGPT asks you to enter the address yourself.</p>
        <ol className="steps">
          <li>Open Plugins in ChatGPT and press the plus sign.</li>
          <li>Choose <strong>Add custom MCP server</strong>.</li>
          <li><span>Name it Second Attempt and paste this address:</span><Address url={ai.server_url} /></li>
          <li>Choose <strong>OAuth</strong>, tick <strong>I understand and want to continue</strong>, and create it.</li>
        </ol>
        <p><a className="btn btn-secondary" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer"><span>Open ChatGPT<span className="visually-hidden"> (opens a new tab)</span></span></a></p>
        <p className="quiet">Your plan decides whether you may add your own server. In a workspace, its admin does.</p>
      </section>
    </div>
  );
}

const LOCAL = /^(localhost|127\.0\.0\.1|\[::1\])$/;

function Connections({ items }: { items: AiConnection[] }) {
  const [leaving, setLeaving] = useState<AiConnection | null>(null);
  const toast = useToast();
  const heading = useKeepFocus(items.length);
  const disconnect = useAction(async (c: AiConnection) => {
    await api.disconnectAi(c.id);
    setLeaving(null);
    invalidate("ai");
    toast(`${theApp(c.app_name, c.kind, true)} is disconnected.`);
  });
  return (
    <section>
      <h2 ref={heading} tabIndex={-1}>Connected</h2>
      <ul className="connections">
        {items.map((c) => (
          <li key={c.id}>
            <h3>{appLabel(c.app_name, c.kind)}</h3>
            <p className="muted small">{c.shares_training ? "Sees your filmed sets and your training from Hevy." : "Sees your filmed sets only."}</p>
            <p className="quiet">{LOCAL.test(c.returns_to) ? "On your computer" : c.returns_to}. {c.last_used_at ? `Last used ${ago(c.last_used_at)}` : "Not used yet"}.</p>
            <Button size="sm" variant="secondary" onClick={() => setLeaving(c)}>Disconnect<span className="visually-hidden"> {appLabel(c.app_name, c.kind)}</span></Button>
          </li>
        ))}
      </ul>
      <Sheet open={!!leaving} onClose={() => setLeaving(null)} title={leaving ? `Disconnect ${appLabel(leaving.app_name, leaving.kind)}?` : ""}>
        <div className="stack">
          <p>It can no longer read anything here, starting now. Its notes and suggestions stay until you delete them.</p>
          <p className="muted">What it already read is in your chats there. Delete those chats to remove it.</p>
          {disconnect.error && <Notice tone="error">{disconnect.error.message}</Notice>}
          <Button block variant="danger" busy={disconnect.busy} onClick={() => leaving && void disconnect.run(leaving)}>Disconnect</Button>
          <Button block variant="quiet" onClick={() => setLeaving(null)}>Keep it connected</Button>
        </div>
      </Sheet>
    </section>
  );
}

function Sees({ ai }: { ai: AiOverview }) {
  const { session } = useSession();
  const training = (kind: "claude" | "chatgpt"): ReactNode => (ai.training_kinds.includes(kind) ? "If you tick it" : "No");
  return (
    <section className="sees">
      <h2>What each app gets</h2>
      <table className="table">
        <thead><tr><td /><th scope="col">Claude</th><th scope="col">ChatGPT</th></tr></thead>
        <tbody>
          <tr><th scope="row">Filmed sets</th><td>Always</td><td>Always</td></tr>
          <tr><th scope="row">Training from Hevy</th><td>{training("claude")}</td><td>{training("chatgpt")}</td></tr>
        </tbody>
      </table>
      {!ai.training_kinds.includes("chatgpt")
        ? <p className="muted small">ChatGPT gets filmed sets only, because personal plans may use what it reads to train models and Hevy does not allow that for its data.</p>
        : session.is_demo && <p className="muted small">This lifter is synthetic, so either app may read all of it.</p>}
      <p className="muted small">Hevy has its own connector for your workout log. Add it next to this one if you want your AI to read every session.</p>
    </section>
  );
}
