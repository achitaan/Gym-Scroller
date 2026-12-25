import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { Call, CallGuess } from "@/contracts";
import { Button, Link, Notice, useToast, useUnits } from "@/ui";
import { shortDate } from "@/ui/dates";
import { Plates, platesPerSide } from "@/ui/Plates";
import { LIFT_NAME, percent } from "@/ui/words";
import { AskButtons } from "../coach/Ask";
import { quoted } from "../coach/appName";
import { NumberInput } from "./Number";
import { Ends, Mark, Scale } from "./Scale";
import { callPrompt, key, list, nameOf } from "./words";

const EMPTY_BAR_KG = 20;
/** Only a load that kilo plates make up exactly is drawn. */
const loadable = (kg: number) => {
  const side = platesPerSide(kg, false);
  return !!side?.length && Math.abs(2 * side.reduce((a, b) => a + b, 0) + EMPTY_BAR_KG - kg) < 0.01;
};

/** A refusal can mean that a sync has settled the call since the page was read, so read it again. */
async function orReload<T>(asked: Promise<T>): Promise<T> {
  try { return await asked; } catch (error) {
    if (error instanceof ApiError && (error.status === 409 || error.status === 404)) invalidate("calls");
    throw error;
  }
}

/** `isNew` moves the reader to a call they have just made. */
export function OpenCall({ call: latest, isNew }: { call: Call; isNew: boolean }) {
  const { weight, system } = useUnits();
  const toast = useToast();
  const [answered, setAnswered] = useState<Call | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const reveal = useRef<HTMLHeadingElement>(null);
  const give = useAction(async (chance: number) => {
    setAnswered(await orReload(api.giveNumber(latest.id, chance)));
    invalidate("calls");
  });
  const drop = useAction(async () => {
    await orReload(api.dropCall(latest.id));
    toast("Call dropped. It is not scored.");
    invalidate("calls");
  });
  useEffect(() => { if (isNew) heading.current?.focus(); }, [isNew]);
  useEffect(() => { if (answered) reveal.current?.focus({ preventScroll: true }); }, [answered]);     // the control that had focus is gone
  // The answer to giving a number arrives before the list does, but a number from an AI only comes with the list.
  const call = answered && latest.needs_your_number ? answered : latest;
  const error = give.error ?? drop.error;
  return (
    <article className="call-open">
      <header>
        <div>
          <h2 ref={heading} tabIndex={-1}><span>{LIFT_NAME[call.lift]}</span> <span className="num call-set">{weight(call.weight_kg)} × {call.reps}</span></h2>
          <p className="quiet">{call.is_demo ? "This lifter is synthetic and logs nothing more, so nothing will settle this call. Its earlier calls, below, show how one ends."
            : `Open until ${shortDate(call.open_until)}. Your next workout with this set decides.`}</p>
        </div>
        {system === "metric" && loadable(call.weight_kg) && <Plates kg={call.weight_kg} height={52} />}
      </header>
      {call.note && <Notice>{call.note}</Notice>}
      {call.needs_your_number ? (
        <>
          <Others call={call} />
          <NumberInput busy={give.busy} onGive={(p) => void give.run(p)} />
        </>
      ) : (call.guesses?.length ?? 0) > 0 && (
        <section className="call-reveal">
          <h3 ref={reveal} tabIndex={-1}>{call.guesses!.length > 1 ? "Side by side" : "Your number is in"}</h3>
          <div><Scale guesses={call.guesses!} /><Ends /></div>
          <ul className="call-callers">
            {call.guesses!.map((g) => <Said key={key(g.caller)} guess={g} />)}
            {call.app_declines && <li><h4><Mark by="app" />The app</h4><p className="muted small">{call.app_declines}</p></li>}
            {!call.called.some((c) => c.by === "ai") && <AskAi id={call.id} />}
          </ul>
        </section>
      )}
      {error && <Notice tone="error">{error.message}</Notice>}
      <Button variant="quiet" size="sm" busy={drop.busy} onClick={() => void drop.run()}>Drop this call</Button>
    </article>
  );
}

function Others({ call }: { call: Call }) {
  const names = call.called.map((c, i) => nameOf(c, i === 0));
  return (
    <p className="muted">
      {names.length > 0 && `${list(names)} ${names.length > 1 ? "have" : "has"} a number already. You see it after you give yours.`}
      {call.app_declines}
    </p>
  );
}

function Said({ guess }: { guess: CallGuess }) {
  const { weight, measure } = useUnits();
  const max = guess.estimate && measure(guess.estimate);
  return (
    <li>
      <h4><Mark by={guess.caller.by} />{nameOf(guess.caller)}</h4>
      <p className="num call-said">{percent(guess.p_make)}</p>
      {max && guess.needs_kg != null && <p className="muted small">This set asks for a max of about {weight(guess.needs_kg)}. Yours is estimated at {max.value} ±{max.sigma} {max.unit}.</p>}
      {guess.reason && (guess.caller.by === "ai" ? <blockquote className="by">{quoted(guess.reason)}</blockquote> : <p className="quiet">{guess.reason}</p>)}
    </li>
  );
}

function AskAi({ id }: { id: string }) {
  const ai = useResource("ai", api.ai).data;
  if (!ai) return null;
  const able = ai.connections.some((c) => c.shares_training);
  return (
    <li>
      <h4><Mark by="ai" />Your AI</h4>
      {able ? <><p className="muted small">It has not called this set. It sees your training, but nobody's number.</p><AskButtons ai={ai} prompt={callPrompt(id)} training about="to call it" /></>
        : ai.connections.length ? <p className="muted small">Your AI app is connected without your training, so it cannot call a set. <Link href="/coach">Change that</Link></p>
          : <p className="muted small">Your own Claude or ChatGPT can call it too. <Link href="/coach">Connect it</Link></p>}
    </li>
  );
}
