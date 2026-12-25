import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction } from "@/api/resource";
import { Button, navigate, Notice, Page, Spinner } from "@/ui";
import { useSession } from "@/ui/session";
import { plural } from "@/ui/words";

/** First read after connecting. The server reports the running workout count, so that is what we show; no invented percentage. */
export function SyncScreen() {
  const { refresh } = useSession();
  const [count, setCount] = useState(0);
  const started = useRef(false);
  const sync = useAction(() => api.sync());
  const [done, setDone] = useState<Awaited<ReturnType<typeof api.sync>> | null>(null);

  const start = async () => {
    const r = await sync.run();
    if (!r) return;
    invalidate();
    await refresh();
    setDone(r);
  };
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void start();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per visit
  }, []);
  useEffect(() => {
    if (!sync.busy) return;
    const t = setInterval(() => void api.session().then((s) => setCount(s.workout_count ?? 0)).catch(() => undefined), 1500);
    return () => clearInterval(t);
  }, [sync.busy]);

  const n = done?.workouts ?? count;
  return (
    <Page>
      <div className="sync">
        <p className="score num" aria-live="polite">{n}</p>
        <h1>{done ? (n === 1 ? "workout read from Hevy" : "workouts read from Hevy") : "workouts read so far"}</h1>
        {!done && !sync.error && <p className="row muted"><Spinner label="Reading your training log. A long history can take a minute." /></p>}
        {sync.error && (
          <Notice tone="error" title="The read stopped" actions={<><Button size="sm" onClick={() => void start()}>Try again</Button><Button size="sm" variant="quiet" onClick={() => navigate("/", { replace: true })}>Carry on with what was read</Button></>}>
            {sync.error.message}
          </Notice>
        )}
        {done && (
          <div className="stack">
            <p className="muted">{plural(done.templates, "exercise")} and {plural(done.routines, "routine")} too.{done.body_weights > 0 && ` ${plural(done.body_weights, "body weight entry", "body weight entries")}.`}</p>
            {done.partial && <Notice tone="warn" title="Part of your history is still missing">{done.message ?? "Hevy limited how fast we can read. Sync again from Account in a few minutes."}</Notice>}
            <div><Button onClick={() => navigate("/", { replace: true })}>See what to do today</Button></div>
          </div>
        )}
      </div>
    </Page>
  );
}
