import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useResource } from "@/api/resource";
import type { CallBoard } from "@/contracts";
import { Page } from "@/ui";
import { useSession } from "@/ui/session";
import { useKeepFocus } from "../coach/Note";
import { Loaded } from "../shared";
import { NewCall } from "./NewCall";
import { OpenCall } from "./OpenCall";
import { Replay } from "./Replay";
import { NotScored, Scoreboard, Settled } from "./Results";
import { settled } from "./words";
import "./calls.css";

export default function CallsScreen() {
  const board = useResource("calls", api.calls);
  useEffect(() => {
    // An AI app gives its number while the lifter is in another tab, so look again when they come back.
    const again = () => { if (document.visibilityState === "visible") invalidate("calls", "ai"); };
    document.addEventListener("visibilitychange", again);
    return () => document.removeEventListener("visibilitychange", again);
  }, []);
  return (
    <Page title="Call it first" back={{ href: "/", label: "Today" }}>
      <p className="lede call-lede">Before a heavy set, say how likely you are to make it. The app says its number and your own AI can too, and none of you sees the others first. Your next workout in Hevy decides who knew you best.</p>
      <Loaded from={board} label="Your calls" rows={5}>{(b) => <Board board={b} />}</Loaded>
    </Page>
  );
}

function Board({ board }: { board: CallBoard }) {
  const { session } = useSession();
  const [made, setMade] = useState<string | null>(null);
  const open = board.calls.filter((c) => c.status === "open");
  const done = board.calls.filter(settled);
  const heading = useKeepFocus(open.length);
  // Without a lift to call there is nobody to compare and nothing to replay, so the page only says what is missing.
  if (board.nothing_to_call && !board.calls.length) return <div className="calls"><NothingToCall why={board.nothing_to_call} /></div>;
  return (
    <div className="calls">
      <div className="calls-main">
        {open.map((c) => <OpenCall key={c.id} call={c} isNew={c.id === made} />)}
        {board.nothing_to_call ? <NothingToCall why={board.nothing_to_call} /> : (
          <section aria-labelledby="new-h">
            <h2 id="new-h" ref={heading} tabIndex={-1}>{open.length ? "Call another set" : "Which set?"}</h2>
            <NewCall board={board} onMade={(c) => setMade(c.id)} />
            {session.is_demo && !open.length && <p className="quiet call-demo">This lifter is synthetic and logs no new workouts, so a call you make here stays open.</p>}
          </section>
        )}
      </div>
      <div className="calls-side">
        <Scoreboard board={board} />
        {session.is_demo && done.length > 0 && <p className="quiet call-demo">The synthetic lifter gave its own numbers at random, so beating it proves nothing. The app's numbers come from the same code that calls real sets.</p>}
      </div>
      <section className="calls-done" aria-labelledby="done-h">
        <h2 id="done-h">Settled</h2>
        {done.length > 0 ? <Settled calls={done} /> : <p className="muted">No call is settled yet. Do the set, log it in Hevy and sync.</p>}
        <NotScored calls={board.calls.filter((c) => c.status === "void")} />
      </section>
      <Replay />
    </div>
  );
}

function NothingToCall({ why }: { why: string }) {
  return (
    <section aria-labelledby="new-h">
      <h2 id="new-h">No lift to call yet</h2>
      <p className="muted">{why}</p>
    </section>
  );
}
