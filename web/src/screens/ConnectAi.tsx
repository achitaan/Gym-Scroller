import { type ReactNode, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/api/client";
import { useAction, useResource } from "@/api/resource";
import type { AiRequest } from "@/contracts";
import { Button, Checkbox, Link, Notice, Page } from "@/ui";
import { useSession } from "@/ui/session";
import { appLabel, quoted } from "./coach/appName";
import { APP_NAME } from "./coach/prompts";
import { Loaded } from "./shared";
import { AuthError, WaysIn } from "./Welcome";

/** Where an AI app sends the lifter to ask for access. Nothing is granted by opening it. */
export function ConnectAiScreen() {
  const { session } = useSession();
  const [id] = useState(() => new URLSearchParams(location.search).get("request"));
  // Someone who tried Hevy while signed in as the synthetic lifter still is, so say that the sign-in failed. After a
  // choice made on this page, the failure in the address is old news.
  const [stayed] = useState(session.authenticated);
  const problem = new URLSearchParams(location.search).get("problem");
  if (problem !== null) return <Problem code={problem} />;
  if (!id) return <Over />;
  return session.authenticated ? <Ask id={id} failure={stayed && <AuthError />} /> : <SignedOut />;
}

function SignedOut() {
  return (
    <Page title="An AI app wants to connect to Second Attempt">
      <div className="agree stack">
        <AuthError />
        <p className="lede">First choose whose sets it would read. Then you see which app is asking and what it would get. Nothing is shared before you agree.</p>
        <WaysIn />
      </div>
    </Page>
  );
}

function End({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Page title={title}>
      <div className="stack measure-col">
        <p className="muted">{children}</p>
        <p><Link href="/coach">Open Coach in Second Attempt</Link></p>
      </div>
    </Page>
  );
}

const Over = () => <End title="This request is no longer open">It ran out, was answered already, or was started in another browser. Go back to Claude or ChatGPT and connect Second Attempt again from there.</End>;

/** The server sends the browser here when it cannot even ask, so there is no request to show. Any site can open this page
 *  too, so it may not say what was shared: nothing here knows. */
function Problem({ code }: { code: string }) {
  if (code === "unknown_app") return <End title="Add Second Attempt to your AI app again">We no longer know the app that sent you here, so it cannot connect. In your AI app, remove Second Attempt from the connectors, then add it again.</End>;
  if (code === "too_many") return <End title="Too many attempts to connect">Wait a few minutes, then connect again from your AI app.</End>;
  return <End title="Your AI app could not connect">It sent something we cannot use. Go back to your AI app and try again from there.</End>;
}

function Ask({ id, failure }: { id: string; failure: ReactNode }) {
  const request = useResource(`ai-request:${id}`, () => api.aiRequest(id));
  const [over, setOver] = useState(false);
  if (over || request.error?.status === 404) return <Over />;
  return (
    <Page title={request.data ? undefined : "An AI app wants to connect"}>
      <Loaded from={request} label="This request" rows={6}>{(r) => <Consent request={r} failure={failure} onOver={() => setOver(true)} />}</Loaded>
    </Page>
  );
}

const KEEPS: Record<AiRequest["kind"], string> = {
  claude: "Anthropic keeps what Claude reads with your chat, under the terms of your account there.",
  chatgpt: "OpenAI keeps what ChatGPT reads with your chat, under the terms of your account there. On a personal plan it may use chats to improve its models, unless you switch that off in ChatGPT.",
  other: "The app keeps what it reads under its own terms. We cannot see what it does with it.",
};

const SETTLE_MS = 1000;
/**
 * Another site can open this page under its own and close itself between the two clicks of a double click. So a press
 * counts only after the page has been in front for a second. The time is read at the press: a drawn state can be late.
 */
function useSettled() {
  const since = useRef(performance.now());
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    let timer = 0;
    const restart = () => {
      since.current = performance.now();
      setSettled(false);
      clearTimeout(timer);
      timer = window.setTimeout(() => setSettled(true), SETTLE_MS);
    };
    const shown = () => { if (document.visibilityState === "visible") restart(); };
    restart();
    window.addEventListener("focus", restart);
    window.addEventListener("pageshow", restart);
    document.addEventListener("visibilitychange", shown);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("focus", restart);
      window.removeEventListener("pageshow", restart);
      document.removeEventListener("visibilitychange", shown);
    };
  }, []);
  return { settled, tooSoon: () => performance.now() - since.current < SETTLE_MS };
}

function Consent({ request: r, failure, onOver }: { request: AiRequest; failure: ReactNode; onOver: () => void }) {
  const { session } = useSession();
  const { settled, tooSoon } = useSettled();
  const [training, setTraining] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const blocked = refused ?? r.training_blocked;
  const [choice, setChoice] = useState<boolean | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const answer = useAction(async (yes: boolean) => {
    setChoice(yes);
    try {
      const { redirect_to } = await (yes ? api.approveAi(r.id, { share_training: training }) : api.denyAi(r.id));
      setNext(redirect_to);
      location.assign(redirect_to);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return onOver();
      if (e instanceof ApiError && e.code === "training_blocked") {
        setTraining(false);
        setRefused(e.message);
      }
      throw e;
    }
  });

  if (next) {
    return (
      <div className="stack measure-col">
        <h1>{choice ? `${appLabel(r.app_name, r.kind)} may read what you chose` : `${appLabel(r.app_name, r.kind)} was not connected`}</h1>
        <p className="lede">You are going back to {r.on_this_computer ? "the program that asked" : r.returns_to}.</p>
        <p className="muted">If nothing happens, <a href={next}>continue by hand</a>.</p>
      </div>
    );
  }
  return (
    <div className="agree">
      <header>
        {failure}
        <div className="stack">
          <h1 className="hero">{r.kind === "other" ? `An app called ${quoted(r.app_name)}` : APP_NAME[r.kind]} wants to connect</h1>
          <p className="muted">It would read what is listed here, leave notes and suggest tests. You decide on each suggestion.{r.kind === "other" && " The app chose its name itself, so check where you go back to."}</p>
        </div>
        <dl className="asker">
          <div><dt>You go back to</dt><dd className="host">{r.on_this_computer ? "This computer" : r.returns_to}</dd></div>
          <div><dt>It would read</dt><dd>{session.is_demo ? "The synthetic lifter" : (session.username ?? "Your account")}</dd></div>
        </dl>
        {r.on_this_computer && <Notice tone="warn" title="This comes from a program on this computer">Any program on it can ask this way and call itself what it likes.</Notice>}
        {r.kind === "other" && !r.on_this_computer && <Notice tone="warn" title="This is not Claude or ChatGPT">Connect only if you know who runs {r.returns_to}.</Notice>}
        {session.is_demo && <Notice title="This data is synthetic">Every set and workout on this account was made by a program. No real person is behind it.</Notice>}
        {!session.is_demo && !session.last_sync_at && <Notice title="Your Hevy log has not been read yet">Sets you film can be shared right away. Read the log afterwards, from Today.</Notice>}
      </header>

      <Group title="Always shared">
        <ul className="bullets">
          <li>What the camera measured in each filmed set: the lift, the date, and for every rep the bar speed, where it slowed, the bar path and whether it was made or missed</li>
          <li>Joint angles, estimated from your pose</li>
          <li>The weight on the bar, only if you typed it in here. Of a set you linked to Hevy it learns that the set is in your log, not the weight.</li>
          <li>The explanations with their evidence for and against, and what limits the reading</li>
        </ul>
      </Group>

      {r.asks_training && (
        <Group title={blocked ? "Not shared with this app" : "Only if you tick this"}>
          <Checkbox checked={training} onChange={setTraining} disabled={!!blocked} describedBy="training">
            <strong>Also share my training from Hevy</strong>
            <span className={blocked ? "small" : "muted small"}>{blocked ?? "It can then also suggest edits to your routines, and say how likely you are to make a set you call."}</span>
          </Checkbox>
          <ul className="bullets" id="training">
            <li>Your lifting: the weights, your Hevy exercise list, strength estimates and trends</li>
            <li>Your plans: routines, tests and their results, your meet plan, and the sets you call before you lift</li>
            <li>Your settings: kg or lb, and when Hevy was last read</li>
            <li>Your other AI apps: their names, what they suggested and the titles of their notes</li>
          </ul>
        </Group>
      )}

      <Group title="It cannot">
        <ul className="bullets">
          <li>Change anything in Hevy. Only you can apply an edit, here.</li>
          <li>See your video. It never leaves your device.</li>
          <li>See any other person.</li>
        </ul>
      </Group>

      <Group title="Who keeps the data">
        <p className="muted">{KEEPS[r.kind]} Disconnecting here stops new access at once, but does not take back what was read.</p>
      </Group>

      <div className="agree-end">
        {answer.error && (
          <Notice tone="error" title="Nothing was shared">
            {answer.error.message}
            {answer.error.code === "training_blocked" && " To connect it for your filmed sets, press Connect again."}
            {answer.error.code === "too_many_ai_apps" && <> <a href="/coach" target="_blank" rel="noopener">Open your apps in a new tab</a></>}
          </Notice>
        )}
        {/* Never the name the app gave itself: it could end our sentence with words of its own. */}
        <p id="started"><strong>Connect only if you just started this yourself in your own {r.kind === "other" ? "app" : APP_NAME[r.kind]}.</strong> If somebody sent you this link, they could read your data.</p>
        <div className="decide">
          <Button aria-describedby="started" busy={answer.busy && choice === true} waiting={answer.busy || !settled} onClick={() => tooSoon() || void answer.run(true)}>Connect</Button>
          <Button variant="secondary" busy={answer.busy && choice === false} waiting={answer.busy} onClick={() => void answer.run(false)}>Do not connect</Button>
        </div>
        <p className="quiet"><Link href="/privacy">Read the privacy page</Link></p>
      </div>
    </div>
  );
}

const Group = ({ title, children }: { title: string; children: ReactNode }) => <section className="agree-group"><h2>{title}</h2><div>{children}</div></section>;
