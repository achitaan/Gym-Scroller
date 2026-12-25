import { useState } from "react";
import { api, hevyStartUrl } from "@/api/client";
import { useAction } from "@/api/resource";
import { Button, Checkbox, Link, navigate, Notice, Sheet } from "@/ui";
import { useSession } from "@/ui/session";
import { StrobeIllustration } from "./StrobeIllustration";

const AUTH_ERRORS: Record<string, string> = {
  access_denied: "You declined access on hevy.com, so nothing was connected or read.",
  not_configured: "This server has no Hevy client credentials, so accounts cannot be connected here yet.",
  exchange_failed: "Hevy did not confirm the sign-in. Nothing was read. Try again in a moment.",
  state_mismatch: "The sign-in took too long or was opened in another tab. Start it again from here.",
};

const authError = () => new URLSearchParams(location.search).get("auth_error");

export function AuthError() {
  const code = authError();
  return code && <Notice tone="warn" title="Hevy was not connected">{AUTH_ERRORS[code] ?? "Hevy did not complete the sign-in. Nothing was read. Try again in a moment."}</Notice>;
}

/** The two ways in. Welcome moves on to Today after the demo starts; the page that connects an AI app stays where it is. */
export function WaysIn({ onDemo }: { onDemo?: () => void }) {
  const { session, setSession } = useSession();
  const [sheet, setSheet] = useState(false);
  const demo = useAction(async () => {
    const s = await api.demo();
    onDemo?.();
    setSession(s);
  });
  return (
    <>
      <div className="welcome-actions">
        {session.hevy_configured && <Button onClick={() => setSheet(true)}>Connect Hevy</Button>}
        <Button variant={session.hevy_configured ? "secondary" : "primary"} busy={demo.busy} onClick={() => void demo.run()}>Try with a synthetic lifter</Button>
      </div>
      {session.hevy_configured
        ? <p className="quiet">The synthetic lifter needs no account. Before you connect yours, you see exactly what is read.</p>
        : <p className="quiet">This server has no Hevy client credentials yet, so accounts cannot be connected here. The synthetic lifter works fully. The person running the server adds credentials as described in the deployment guide.</p>}
      {demo.error && <Notice tone="error" title="The synthetic lifter did not load">{demo.error.message}</Notice>}
      <ConnectSheet open={sheet} onClose={() => setSheet(false)} />
    </>
  );
}

export function WelcomeScreen({ expired }: { expired: boolean }) {
  return (
    <div className="welcome">
      <div className="welcome-copy">
        <AuthError />
        {expired && !authError() && <Notice tone="warn" title="Your session ended">Connect again to continue. If you disconnected Second Attempt inside Hevy, your data here has been deleted.</Notice>}
        <h1>You missed the lift. Find out where, then fix one thing.</h1>
        <p className="lede">Hevy knows what you lifted. It cannot see how the bar moved. Film a squat, bench or deadlift: Second Attempt finds where the bar slowed and turns that into one test in your Hevy routine. Connect your own Claude or ChatGPT and argue with the finding.</p>
        <WaysIn onDemo={() => navigate("/", { replace: true })} />
      </div>
      <StrobeIllustration />
      <ol className="loop">
        <li><strong>Film</strong> the set. The video stays on your phone.</li>
        <li><strong>Find</strong> the height where the bar lost speed.</li>
        <li><strong>Test</strong> one change for a few sessions.</li>
        <li><strong>Read</strong> the result against a pass mark set in advance.</li>
        <li><strong>Plan</strong> nine attempts from your own numbers.</li>
      </ol>
    </div>
  );
}

function ConnectSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [measurements, setMeasurements] = useState(false);
  const [leaving, setLeaving] = useState(false);
  return (
    <Sheet open={open} onClose={onClose} title="Before you connect">
      <div className="stack">
        <dl className="consent">
          <div><dt>What is read</dt><dd>Your workouts, exercises and routines, to follow your strength and check your tests. Also your username, picture and weight unit.</dd></div>
          <div><dt>What is written</dt><dd>Nothing on its own. A routine changes only after you see the exact edit and press Apply.</dd></div>
          <div><dt>Who else sees it</dt><dd>No other lifter. No AI provider either, unless you connect your own Claude or ChatGPT and agree to what it sees. We never use your data to train a model.</dd></div>
          <div><dt>How to undo it</dt><dd>Disconnect in Account. That deletes everything Second Attempt holds about you.</dd></div>
        </dl>
        <div className="rule" style={{ paddingTop: 8 }}>
          <Checkbox checked={measurements} onChange={setMeasurements}>
            <strong>Also read my body weight</strong><br />
            <span className="quiet">Optional. Only used for a DOTS score in the meet planner. No other body measurement is stored.</span>
          </Checkbox>
        </div>
        <Button block busy={leaving} onClick={() => { setLeaving(true); location.assign(hevyStartUrl(measurements)); }}>Continue to hevy.com</Button>
        <p className="quiet">You sign in on hevy.com. Second Attempt never sees your password. <Link href="/privacy">Read the privacy page</Link></p>
      </div>
    </Sheet>
  );
}
