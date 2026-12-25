import { useState } from "react";
import { api, exportUrl, hevyStartUrl } from "@/api/client";
import { forgetAll, invalidate, useAction, useResource } from "@/api/resource";
import type { UnitSystem } from "@/contracts";
import { Button, ButtonLink, Link, navigate, Notice, Page, Segmented, Sheet, useToast } from "@/ui";
import { ago } from "@/ui/dates";
import { useSession } from "@/ui/session";
import { chooseTheme, type ThemeChoice, themeChoice } from "@/ui/theme";
import { plural } from "@/ui/words";
import { appLabel } from "./coach/appName";
import { deleteAllClips, deleteClip } from "./film/clips";
import { SyncButton } from "./Today";

export function AccountScreen() {
  const { session, setSession, refresh } = useSession();
  const toast = useToast();
  const [theme, setTheme] = useState<ThemeChoice>(themeChoice);
  const [confirming, setConfirming] = useState(false);
  const ai = useResource("ai", api.ai);
  const demo = !!session.is_demo;
  const units = useAction(async (u: UnitSystem) => {
    setSession({ ...session, units: u });
    try {
      setSession(await api.setUnits(u));
    } catch (e) {
      setSession(session);
      throw e;
    }
  });
  const forget = useAction(async () => {
    setSession(await api.stopBodyWeight());
    invalidate();
    toast("Your body weight was deleted here. Hevy still has it.");
  });
  const leave = useAction(async (kind: "logout" | "disconnect") => {
    const filmed = demo ? await api.analyses() : [];   // another account's clips can be in this browser too
    await (kind === "logout" ? api.logout() : api.disconnect());
    await (kind === "disconnect" ? deleteAllClips() : Promise.all(filmed.map((a) => deleteClip(a.id))));
    await refresh(); // first, so no signed-in screen mounts without a session
    forgetAll();
    navigate("/", { replace: true });
    if (kind === "disconnect") toast(demo ? "The synthetic lifter was deleted." : "Disconnected. Everything we held about you was deleted.");
  });

  return (
    <Page title={demo ? "Synthetic lifter" : (session.username ?? "Account")}>
      <div className="settings">
        {demo && <Notice title="Everything here is generated">The workouts, routines and filmed set on this account were made by a program to show how Second Attempt works. No real person lifted them, and nothing you apply is sent to Hevy.</Notice>}
        <Row title="Hevy log" note={`${plural(session.workout_count ?? 0, "workout")}${session.last_sync_at ? `, read ${ago(session.last_sync_at)}` : ", not read yet"}`}><SyncButton /></Row>
        <Row title="Units" note="For everything shown here. Meets are always loaded in kilograms.">
          <Segmented label="Units" value={session.units ?? "metric"} disabled={units.busy} onChange={(u) => void units.run(u)} options={[{ value: "metric", label: "kg" }, { value: "imperial", label: "lb" }]} />
        </Row>
        {units.error && <Notice tone="error">{units.error.message}</Notice>}
        <Row title="Appearance">
          <Segmented label="Appearance" value={theme} onChange={(t) => { setTheme(t); chooseTheme(t); }} options={[{ value: "system", label: "System" }, { value: "light", label: "Light" }, { value: "dark", label: "Dark" }]} />
        </Row>
        {!demo && (
          <Row title="Body weight" note={session.body_measurements_consent ? "Read from Hevy with your consent, for a DOTS score in the meet planner. Only the weight is stored." : "Not read. If you allow it, only the weight is stored, for a DOTS score in the meet planner. Hevy asks you to confirm."}>
            {session.body_measurements_consent
              ? <Button variant="secondary" busy={forget.busy} onClick={() => void forget.run()}>Stop and delete it</Button>
              : <Button variant="secondary" onClick={() => location.assign(hevyStartUrl(true))}>Allow on hevy.com</Button>}
          </Row>
        )}
        {forget.error && <Notice tone="error">{forget.error.message}</Notice>}
        <Row title="Your AI apps" note={ai.data && (ai.data.connections.length ? `${ai.data.connections.length} connected: ${ai.data.connections.map((c) => appLabel(c.app_name, c.kind)).join(", ")}.` : "None connected.")}><ButtonLink href="/coach" variant="secondary">Open Coach</ButtonLink></Row>
        <Row title="Your data" note="A JSON file with everything stored about you."><a className="btn btn-secondary" href={exportUrl} download>Export</a></Row>
        <Row title={demo ? "Leave the synthetic lifter" : "Sign out"} note={demo ? "Deletes this synthetic lifter and takes you to the start, where you can connect your own account." : "Ends this browser's session. Your data stays."}>
          <Button variant="secondary" busy={leave.busy} onClick={() => void leave.run("logout")}>{demo ? "Leave" : "Sign out"}</Button>
        </Row>
        {!demo && (
          <Row title="Disconnect Hevy" note="Deletes the keys to your Hevy account, and your workouts, filmed sets, tests and notes, from Second Attempt. AI apps lose access. Your Hevy account is not touched.">
            <Button variant="danger" onClick={() => setConfirming(true)}>Disconnect and delete</Button>
          </Row>
        )}
        {leave.error && <Notice tone="error">{leave.error.message}</Notice>}
        <p className="quiet"><Link href="/privacy">Privacy</Link> and <Link href="/terms">terms</Link></p>
      </div>
      <Sheet open={confirming} onClose={() => setConfirming(false)} title="Disconnect and delete?">
        <div className="stack">
          <p>This deletes, right away and for good:</p>
          <ul className="bullets"><li>your copy of {plural(session.workout_count ?? 0, "workout")} and your routines</li><li>every filmed set and its measurements</li><li>every test and its result</li><li>the notes your AI wrote, and its access</li><li>the keys that let us read your Hevy account</li></ul>
          <p className="muted">Routine edits you already applied stay in Hevy. <a href={exportUrl} download>Export your data first</a> if you want a copy.</p>
          <Button block variant="danger" busy={leave.busy} onClick={() => void leave.run("disconnect")}>Disconnect and delete</Button>
          <Button block variant="quiet" onClick={() => setConfirming(false)}>Keep my account connected</Button>
        </div>
      </Sheet>
    </Page>
  );
}

function Row({ title, note, children }: { title: string; note?: string; children?: React.ReactNode }) {
  return (
    <section className="setting">
      <div><h2>{title}</h2>{note && <p className="quiet">{note}</p>}</div>
      {children}
    </section>
  );
}
