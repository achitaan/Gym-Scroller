import { useState } from "react";
import { api } from "@/api/client";
import { useResource } from "@/api/resource";
import type { LiftProgress, Lift, Workout } from "@/contracts";
import { Button, ButtonLink, Link, MeasureText, Notice, Page, useUnits } from "@/ui";
import { type Miss, ProgressChart } from "@/ui/charts/ProgressChart";
import { longDate, shortDate } from "@/ui/dates";
import { Light } from "@/ui/Plates";
import { TrendGlyph } from "@/ui/TrendGlyph";
import { LIFT_NAME, PLUS_MINUS, trendLabel } from "@/ui/words";
import { CallThisLift } from "./calls/Teaser";
import { Loaded } from "./shared";

/** Same rule the server counts misses with: marked as failure in Hevy, or a loaded set with zero reps. */
function missesOf(workouts: Workout[], p: LiftProgress): Miss[] {
  const ids = new Set(p.template_ids);
  return workouts.flatMap((w) => w.exercises.filter((e) => ids.has(e.template_id)).flatMap((e) =>
    e.sets.filter((s) => s.weight_kg && s.type !== "warmup" && (s.type === "failure" || s.reps === 0)).map((s) => ({ day: w.start_time, weightKg: s.weight_kg! }))));
}

/** Up to 300 workouts, so failed sets line up with the whole chart. */
async function longLog(): Promise<Workout[]> {
  const out: Workout[] = [];
  for (let page = 0; page < 3; page++) {
    const got = await api.workouts(100, out.at(-1)?.start_time);
    out.push(...got);
    if (got.length < 100) break;
  }
  return out;
}

export function LiftScreen({ lift }: { lift: Lift }) {
  const progress = useResource("progress", api.progress);
  return (
    <Page title={LIFT_NAME[lift]} back={{ href: "/", label: "Today" }} actions={<ButtonLink href="/film" variant="secondary" size="sm">Film this lift</ButtonLink>}>
      <Loaded from={progress} label="This lift" rows={5}>
        {(all) => {
          const p = all.find((x) => x.lift === lift);
          return p && p.points.length > 0 ? <Detail p={p} /> : (
            <Notice title={`No ${LIFT_NAME[lift].toLowerCase()} sets to work from`} actions={<ButtonLink href="/film" size="sm">Film one anyway</ButtonLink>}>
              {p?.current_e1rm.reason ?? p?.verdict_reason ?? "Log a barbell set in Hevy and sync."}
            </Notice>
          );
        }}
      </Loaded>
    </Page>
  );
}

const FIRST_ROWS = 10;

function Detail({ p }: { p: LiftProgress }) {
  const [all, setAll] = useState(false);
  const { weight } = useUnits();
  const workouts = useResource("workouts:long", longLog);
  const analyses = useResource("analyses", api.analyses);
  const misses = workouts.data ? missesOf(workouts.data, p) : [];
  const last = p.points.at(-1)!;
  const filmed = analyses.data?.filter((a) => a.lift === p.lift) ?? [];
  return (
    <div className="lift-detail">
      <div className="stack">
        <dl className="readout readout-3">
          <div><dt>Estimated max</dt><dd className="big"><MeasureText measure={p.current_e1rm} /></dd></div>
          <div><dt>Change per week</dt><dd className="big"><MeasureText measure={p.slope_kg_per_week} signed note={false} /></dd></div>
          <div><dt><span className="trend"><TrendGlyph verdict={p.verdict} />{trendLabel(p)}</span></dt><dd className="muted small">{p.verdict_reason}</dd></div>
        </dl>
        <p className="quiet">{PLUS_MINUS}</p>
      </div>
      <CallThisLift lift={p.lift} />
      <ProgressChart progress={p} misses={misses} />
      <div className="lift-cols">
        <section aria-labelledby="sets-h">
          <h2 id="sets-h">Best set per session</h2>
          <div className="stack">
            <table className="table">
              <thead><tr><th scope="col">Date</th><th scope="col">Set</th><th scope="col" className="r">Est. max</th></tr></thead>
              <tbody>
                {[...p.points].reverse().slice(0, all ? undefined : FIRST_ROWS).map((q, i) => (
                  <tr key={`${q.workout_id}-${i}`}>
                    <td>{shortDate(q.day)}</td>
                    <td>{weight(q.weight_kg)} × {q.reps}{q.rpe != null && ` @ ${q.rpe}`}</td>
                    <td className="r num-cell">{weight(q.e1rm.value)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {p.points.length > FIRST_ROWS && <div><Button variant="secondary" size="sm" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${p.points.length} sessions`}</Button></div>}
          </div>
        </section>
        <div className="stack-lg">
          <Similar lift={p.lift} loadKg={last.weight_kg} reps={last.reps} />
          {misses.length > 0 && (
            <section aria-labelledby="miss-h">
              <h2 id="miss-h">Failed sets</h2>
              <ul className="lines">{misses.map((m, i) => <li key={i}><Light result="miss" size={18} /><span>{weight(m.weightKg)}</span><span className="quiet">{longDate(m.day)}</span></li>)}</ul>
            </section>
          )}
          <section aria-labelledby="film-h">
            <h2 id="film-h">Filmed sets</h2>
            {filmed.length ? (
              <ul className="lines">{filmed.map((a) => <li key={a.id}><Link href={`/film/${a.id}`}>{a.load_kg != null ? weight(a.load_kg) : "Load not entered"}, {a.metrics.reps_detected} {a.metrics.reps_detected === 1 ? "rep" : "reps"}</Link><span className="quiet">{shortDate(a.created_at)}</span></li>)}</ul>
            ) : <p className="muted small">None yet. Film a heavy set from the side, with the whole plate in view.</p>}
          </section>
        </div>
      </div>
    </div>
  );
}

function Similar({ lift, loadKg, reps }: { lift: Lift; loadKg: number; reps: number }) {
  const { weight } = useUnits();
  const similar = useResource(`similar:${lift}:${loadKg}:${reps}`, () => api.similar(lift, loadKg, reps));
  return (
    <section aria-labelledby="sim-h">
      <h2 id="sim-h">Closest to your last {weight(loadKg)} × {reps}</h2>
      <Loaded from={similar} label="Similar sets">
        {(xs) => xs.length ? (
          <ul className="lines tall">
            {xs.map((s, i) => (
              <li key={i}>
                <div><strong>{weight(s.set.weight_kg)} × {s.set.reps ?? "?"}{s.set.rpe != null && ` @ ${s.set.rpe}`}</strong><p className="quiet">{s.why}</p></div>
                <span className="quiet">{shortDate(s.day)}</span>
              </li>
            ))}
          </ul>
        ) : <p className="muted small">Nothing in your log is close to this load and rep count.</p>}
      </Loaded>
    </section>
  );
}
