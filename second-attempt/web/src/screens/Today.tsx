import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { CoachBrief, LiftProgress, Recommendation, Session, Workout } from "@/contracts";
import { Button, ButtonLink, Icon, Link, navigate, Notice, Page, useToast, useUnits } from "@/ui";
import { ago, shortDate } from "@/ui/dates";
import { useSession } from "@/ui/session";
import { LIFT_NAME, plural, trendLabel } from "@/ui/words";
import { Sparkline } from "@/ui/charts/ProgressChart";
import { TrendGlyph } from "@/ui/TrendGlyph";
import { EvidenceList, Limits, Loaded } from "./shared";

export function TodayScreen() {
  const { session } = useSession();
  const empty = (session.workout_count ?? 0) === 0;
  const coach = useResource("coach", api.coach);
  const progress = useResource("progress", api.progress);
  if (empty) return <NewAccount session={session} />;
  return (
    <Page>
      <div className="today">
        <section className="today-brief" aria-label="What to do next">
          <Loaded from={coach} label="Your brief" rows={5}>{(b) => <Brief brief={b} />}</Loaded>
        </section>
        <aside className="today-trace">
          {coach.data && <Trace brief={coach.data} />}
        </aside>
        <section className="today-lifts" aria-labelledby="lifts-h">
          <h2 id="lifts-h">Your three lifts</h2>
          <Loaded from={progress} label="Your lifts">{(ps) => <LiftBoard items={ps} />}</Loaded>
        </section>
        <section className="today-log" aria-labelledby="log-h">
          <div className="row between">
            <h2 id="log-h">Workouts</h2>
            {session.last_sync_at && <span className="quiet">Synced {ago(session.last_sync_at)}</span>}
          </div>
          <Workouts />
        </section>
      </div>
    </Page>
  );
}

function NewAccount({ session }: { session: Session }) {
  return (
    <Page title="Your Hevy log is empty">
      <div className="stack measure-col">
        <p className="muted">Strength estimates, tests and meet plans need logged sets. Log a session with a barbell squat, bench press or deadlift in Hevy, then sync.</p>
        <p className="muted">You do not have to wait to film. Bar speed and bar path come from the video alone.</p>
        <div className="row"><ButtonLink href="/film">Film a set</ButtonLink><SyncButton /></div>
        {session.last_sync_at && <p className="quiet">Last checked {ago(session.last_sync_at)}.</p>}
      </div>
    </Page>
  );
}

export function SyncButton() {
  const { refresh } = useSession();
  const toast = useToast();
  const sync = useAction(async () => {
    const r = await api.sync();
    invalidate();
    await refresh();
    toast(r.partial ? (r.message ?? "Part of your history was read. Sync again later for the rest.") : `Up to date. ${plural(r.workouts, "workout")} read.`);
  });
  useEffect(() => { if (sync.error) toast(sync.error.message, "error"); }, [sync.error, toast]);
  return <Button variant="secondary" busy={sync.busy} onClick={() => void sync.run()}>{sync.busy ? "Reading Hevy" : "Sync with Hevy"}</Button>;
}

function Brief({ brief }: { brief: CoachBrief }) {
  const [first, ...rest] = [...brief.recommendations].sort((a, b) => a.priority - b.priority);
  if (!first) return <><h1>{brief.headline}</h1><p className="lede">Nothing in your recent log calls for a change. Film your next heavy set to look closer.</p><p style={{ marginTop: 24 }}><ButtonLink href="/film">Film a set</ButtonLink></p></>;
  return (
    <>
      <p className="headline">{brief.headline}</p>
      <h1 className="hero">{first.title}</h1>
      <p className="lede">{first.body}</p>
      <div className="row" style={{ marginTop: 24 }}><RecAction rec={first} /></div>
      <Why rec={first} />
      {rest.length > 0 && (
        <div className="then">
          <h2>After that</h2>
          <ul>
            {rest.slice(0, 2).map((r) => (
              <li key={r.id}>
                <h3>{r.title}</h3>
                <p className="muted">{r.body}</p>
                <RecAction rec={r} quiet />
                <Why rec={r} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

const SUPPORT = (c: number) => (c >= 0.7 ? "Strong support in your data" : c >= 0.4 ? "Moderate support in your data" : "Weak support in your data");

function Why({ rec }: { rec: Recommendation }) {
  return (
    <details className="why">
      <summary><span>Why this</span><span className="quiet">{SUPPORT(rec.confidence)}</span></summary>
      <EvidenceList items={rec.evidence} />
      <Limits items={rec.limits} />
    </details>
  );
}

function RecAction({ rec, quiet }: { rec: Recommendation; quiet?: boolean }) {
  const toast = useToast();
  const save = useAction(async () => {
    const draft = rec.experiment!;
    const e = await api.saveExperiment(draft);
    invalidate("experiments", "coach");
    navigate(`/tests/${encodeURIComponent(e.id)}`);
  });
  useEffect(() => { if (save.error) toast(save.error.message, "error"); }, [save.error, toast]);
  const look = { variant: quiet ? "quiet" : "primary", size: quiet ? "sm" : "md" } as const;
  if (rec.action === "open_film") return <ButtonLink href="/film" {...look}>Film a set</ButtonLink>;
  if (rec.action === "open_meet") return <ButtonLink href="/platform" {...look}>Plan attempts</ButtonLink>;
  if (rec.action === "open_proposal") return <ButtonLink href="/tests" {...look}>Review the routine edit</ButtonLink>;
  if (rec.action === "open_experiment") {
    if (rec.experiment) return <Button {...look} busy={save.busy} onClick={() => void save.run()}>Look at the test</Button>;
    return <ButtonLink href="/tests" {...look}>Open your tests</ButtonLink>;
  }
  return rec.lift ? <ButtonLink href={`/lift/${rec.lift}`} {...look}>See your {LIFT_NAME[rec.lift].toLowerCase()} history</ButtonLink> : null;
}

function Trace({ brief }: { brief: CoachBrief }) {
  const [wide] = useState(() => matchMedia("(min-width: 900px)").matches);
  return (
    <details className="trace" open={wide}>
      <summary>How this was worked out</summary>
      <p className="quiet">{plural(brief.workouts_considered, "workout")} from the last {brief.data_window_days} days. Rules you can inspect, no language model.</p>
      <ol>{brief.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
    </details>
  );
}

function LiftBoard({ items }: { items: LiftProgress[] }) {
  const { measure } = useUnits();
  if (items.every((p) => p.points.length === 0)) {
    return <Notice title="No barbell squat, bench press or deadlift found">Second Attempt reads the three competition lifts and their close barbell variants. Machine and dumbbell work is kept in your log but not used for strength estimates.</Notice>;
  }
  return (
    <ul className="lifts">
      {items.map((p) => {
        const m = measure(p.current_e1rm);
        return (
          <li key={p.lift}>
            <Link href={`/lift/${p.lift}`}>
              <h3>{LIFT_NAME[p.lift]}</h3>
              {m ? (
                <p className="lift-num"><span className="num">{m.value}<small>{m.unit}</small></span>{m.sigma && <span className="quiet">±{m.sigma} est. max</span>}</p>
              ) : <p className="muted small">{p.current_e1rm.reason ?? "No sets logged yet."}</p>}
              <Sparkline progress={p} />
              <p className="trend"><TrendGlyph verdict={p.verdict} />{trendLabel(p)}<Icon name="next" width={16} height={16} /></p>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

const PAGE = 8;
function Workouts() {
  const first = useResource("workouts", () => api.workouts(PAGE));
  const [more, setMore] = useState<Workout[]>([]);
  const [end, setEnd] = useState(false);
  const next = useAction(async (before: string) => {
    const page = await api.workouts(PAGE, before);
    setMore((m) => [...m, ...page]);
    if (page.length < PAGE) setEnd(true);
  });
  return (
    <Loaded from={first} label="Your workouts">
      {(head) => {
        const seen = new Set<string>();
        const all = [...head, ...more].filter((w) => !seen.has(w.id) && seen.add(w.id));
        return (
          <>
            <ul className="log">{all.map((w) => <WorkoutRow key={w.id} w={w} />)}</ul>
            {next.error && <Notice tone="error">{next.error.message}</Notice>}
            {!end && head.length === PAGE && <Button variant="secondary" size="sm" busy={next.busy} onClick={() => void next.run(all.at(-1)!.start_time)}>Show older</Button>}
          </>
        );
      }}
    </Loaded>
  );
}

function WorkoutRow({ w }: { w: Workout }) {
  const { weight } = useUnits();
  const sets = w.exercises.reduce((n, e) => n + e.sets.length, 0);
  return (
    <li>
      <details>
        <summary>
          <span className="num log-date">{shortDate(w.start_time)}</span>
          <span className="log-title">{w.title}</span>
          <span className="quiet">{plural(sets, "set")}</span>
          <Icon name="down" width={16} height={16} />
        </summary>
        <dl>
          {w.exercises.map((e) => (
            <div key={e.index}>
              <dt>{e.title}</dt>
              <dd>
                {e.sets.map((s) => (
                  <span key={s.index} className={s.type === "warmup" ? "set warm" : "set"}>
                    {s.weight_kg != null ? weight(s.weight_kg) : s.duration_s != null ? `${s.duration_s} s` : "Body weight"}{s.reps != null && ` × ${s.reps}`}{s.rpe != null && ` @ ${s.rpe}`}{s.type === "warmup" && " (warm-up)"}
                  </span>
                ))}
              </dd>
            </div>
          ))}
        </dl>
      </details>
    </li>
  );
}
