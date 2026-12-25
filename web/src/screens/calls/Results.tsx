import { useState } from "react";
import type { Call, CallBoard, CallDuel } from "@/contracts";
import { Button, useUnits } from "@/ui";
import { shortDate } from "@/ui/dates";
import { LIFT_NAME, percent, plural } from "@/ui/words";
import { Mark, Scale } from "./Scale";
import { closestText, duelTitle, key, nameOf, outcomeText } from "./words";

const FIRST = 5;

export function Settled({ calls }: { calls: Call[] }) {
  const [all, setAll] = useState(false);
  return (
    <>
      <ul className="call-results">{(all ? calls : calls.slice(0, FIRST)).map((c) => <Result key={c.id} call={c} />)}</ul>
      {calls.length > FIRST && <Button size="sm" variant="secondary" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${calls.length}`}</Button>}
    </>
  );
}

function Result({ call }: { call: Call }) {
  const { weight } = useUnits();
  const guesses = call.guesses ?? [];
  const late = guesses.some((g) => g.counts === false);
  return (
    <li>
      <div>
        <h3>{LIFT_NAME[call.lift]} {weight(call.weight_kg)} × {call.reps}</h3>
        <p className="quiet">{outcomeText(call)}, {shortDate(call.settled_on!)}</p>
      </div>
      <div className="call-result">
        {guesses.length > 0 && <Scale guesses={guesses} made={call.status === "made"} />}
        <p className="call-key">{guesses.map((g) => <span key={key(g.caller)}><Mark by={g.caller.by} size={14} />{nameOf(g.caller)} <strong>{percent(g.p_make)}</strong>{g.counts === false && " (too late)"}</span>)}</p>
        <p className="quiet">{[closestText(call), call.note, late && "A number given after the workout began does not count."].filter(Boolean).join(" ")}</p>
      </div>
    </li>
  );
}

export function NotScored({ calls }: { calls: Call[] }) {
  const { weight } = useUnits();
  if (!calls.length) return null;
  return (
    <details className="why">
      <summary><span>{plural(calls.length, "call")} not scored</span></summary>
      <ul className="lines tall">
        {calls.map((c) => <li key={c.id}><div><strong>{LIFT_NAME[c.lift]} {weight(c.weight_kg)} × {c.reps}</strong><p className="quiet">{c.note}</p></div><span className="quiet">{shortDate(c.created_at)}</span></li>)}
      </ul>
    </details>
  );
}

export function Scoreboard({ board }: { board: CallBoard }) {
  return (
    <section aria-labelledby="score-h">
      <h2 id="score-h">Who knows you best</h2>
      {board.duels.length > 0
        ? <ul className="call-duels">{board.duels.map((d) => <Duel key={key(d.a) + key(d.b)} duel={d} />)}</ul>
        : <p className="muted">Nobody yet. Two callers are compared once {board.enough_calls} sets that both of them called are done.</p>}
      <details className="why">
        <summary><span>How points work</span></summary>
        <div className="stack small muted">
          <p>Say 80% and make it, and you are 20 points off. Say 80% and miss it, and you are 80 off. The average counts large errors more than small ones, so the number you really believe is always your best one.</p>
          <p>Two callers are compared only on sets both of them called in time. Weight and the number of calls earn nothing.</p>
        </div>
      </details>
    </section>
  );
}

function Duel({ duel }: { duel: CallDuel }) {
  const rows = duel.a_off != null && duel.b_off != null ? [{ who: duel.a, off: duel.a_off }, { who: duel.b, off: duel.b_off }] : [];
  return (
    <li>
      <h3>{duelTitle(duel)}</h3>
      {rows.length > 0 && (
        <dl>
          {rows.map(({ who, off }) => (
            <div key={key(who)}>
              <dt><Mark by={who.by} size={14} />{nameOf(who)}</dt>
              <dd><span className="num">{Math.round(off)}</span> points off</dd>
              <dd className="call-bar" aria-hidden="true"><i style={{ width: `${off}%` }} /></dd>
            </div>
          ))}
        </dl>
      )}
      <p className="muted small">{duel.reading}{rows.length > 0 && ` Over ${plural(duel.calls, "shared call")}, lower is better.`}</p>
    </li>
  );
}
