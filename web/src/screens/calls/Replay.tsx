import { api } from "@/api/client";
import { useResource } from "@/api/resource";
import type { CallReplay, ReplayedSet } from "@/contracts";
import { useUnits } from "@/ui";
import { shortDate } from "@/ui/dates";
import { LIFT_NAME, percent } from "@/ui/words";
import { Limits, Loaded } from "../shared";

export function Replay() {
  const replay = useResource("replay", api.replayCalls);
  return (
    <section className="call-replay" aria-labelledby="replay-h">
      <h2 id="replay-h">How well would the app have called your past sets?</h2>
      <Loaded from={replay} label="The replay of your log" rows={4}>{(r) => <Found r={r} />}</Loaded>
    </section>
  );
}

function Found({ r }: { r: CallReplay }) {
  return (
    <>
      <p className="lede">{r.reading}</p>
      <div className="call-replay-cols">
        {r.bins.length > 0 && (
          <div>
            <table className="table">
              <thead><tr><th scope="col">When the app said about</th><th scope="col">you made</th><th scope="col" className="r">which is</th></tr></thead>
              <tbody>{r.bins.map((b) => <tr key={b.low}><th scope="row" className="num-cell">{percent(b.said)}</th><td>{b.made} of {b.sets}</td><td className="r num-cell">{percent(b.made / b.sets)}</td></tr>)}</tbody>
            </table>
          </div>
        )}
        <Sets title="Your misses, and the chance the app gave you" items={r.misses} />
        <Sets title="Made against the odds" items={r.against_the_odds} />
      </div>
      <Limits title="What this cannot show" items={r.limits} />
    </>
  );
}

function Sets({ title, items }: { title: string; items: ReplayedSet[] }) {
  const { weight } = useUnits();
  if (!items.length) return null;
  return (
    <div>
      <h3>{title}</h3>
      <ul className="lines">
        {items.map((s, i) => <li key={i}><span><strong className="num-cell">{percent(s.p_make)}</strong> for {LIFT_NAME[s.lift].toLowerCase()} {weight(s.weight_kg)} × {s.reps}</span><span className="quiet">{shortDate(s.day)}</span></li>)}
      </ul>
    </div>
  );
}
