import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { CoachBrief, CoachNote, LiftProgress, Recommendation, Session, Workout } from "@/contracts";
import { Button, ButtonLink, Icon, Link, navigate, Notice, Page, useToast, useUnits } from "@/ui";
import { ago, shortDate } from "@/ui/dates";
import { useSession } from "@/ui/session";
import { LIFT_NAME, plural, trendLabel } from "@/ui/words";
import { LoggedSparkline, Sparkline } from "@/ui/charts/ProgressChart";
import { TrendGlyph } from "@/ui/TrendGlyph";
import { CallTeaser } from "./calls/Teaser";
import { quoted, theApp } from "./coach/appName";
import { isUnseen, newestFirst, notesSeen, suggestedEdits, suggestedTests } from "./coach/prompts";
import { inPlainText } from "./coach/noteText";
import { EXAMPLE_PAGE } from "./film/example";
import { type LoggedLine, loggedLine, mostLogged, type TopSet } from "./mostLogged";
import { EvidenceList, Limits, Loaded } from "./shared";

const RECENT = 100;   // the most the server returns at once

export function TodayScreen() {
  const { session } = useSession();
  const empty = (session.workout_count ?? 0) === 0;
  const coach = useResource("coach", api.coach);
  const progress = useResource("progress", api.progress);
  // Asked for already here, so that every line stands when the brief does. What is below waits for it, or it would jump.
  useResource("calls", api.calls);
  useResource("ai", api.ai);
  useResource("workouts", latest);
  const placed = [coach, progress].every((r) => r.data !== undefined || r.error !== undefined);
  if (empty) return <NewAccount session={session} />;
  const noBarbell = progress.data?.every((p) => p.points.length === 0);
  return (
    <Page>
      <div className="today">
        <section className="today-brief" aria-label="What to do next">
          {!coach.data && <h1 className="visually-hidden">Today</h1>}
          <Loaded from={coach} label="Your brief" rows={5}>{(b) => <Brief brief={b} />}</Loaded>
        </section>
        <aside className="today-trace">
          {coach.data && <Trace brief={coach.data} />}
        </aside>
        {placed && (
          <>
            <section className="today-lifts" aria-labelledby="lifts-h">
              <h2 id="lifts-h" tabIndex={-1} style={{ scrollMarginTop: 16 }}>{noBarbell ? "Your exercises" : "Your three lifts"}</h2>
              <Loaded from={progress} label="Your lifts">{(ps) => (noBarbell ? <OtherExercises /> : <LiftBoard items={ps} />)}</Loaded>
            </section>
            <section className="today-log" aria-labelledby="log-h">
              <div className="row between">
                <h2 id="log-h">Workouts</h2>
                {session.last_sync_at && <span className="quiet">Synced {ago(session.last_sync_at)}</span>}
              </div>
              <Workouts />
            </section>
          </>
        )}
      </div>
    </Page>
  );
}

function NewAccount({ session }: { session: Session }) {
  if (!session.last_sync_at) {
    return (
      <Page title="Your Hevy log has not been read yet">
        <div className="stack measure-col">
          <p className="muted">Second Attempt is connected but holds none of your workouts. Reading them usually takes under a minute.</p>
          <div className="row"><ButtonLink href="/sync">Read my log</ButtonLink><ButtonLink href="/film" variant="secondary">Film a set</ButtonLink></div>
        </div>
      </Page>
    );
  }
  return (
    <Page title="Your Hevy log is empty">
      <div className="stack measure-col">
        <p className="muted">Strength estimates, tests and meet plans need logged sets. Log a session with a barbell squat, bench press or deadlift in Hevy, then sync.</p>
        <p className="muted">You do not have to wait to film. Bar speed and bar path come from the video alone. <Link href={EXAMPLE_PAGE}>See an example of a filmed set</Link></p>
        <div className="row"><ButtonLink href="/film">Film a set</ButtonLink><SyncButton /></div>
        <p className="quiet">Last checked {ago(session.last_sync_at)}.</p>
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
  if (!first) return <><h1>{brief.headline}</h1><p className="lede">Nothing in your recent log calls for a change. Film your next heavy set to look closer.</p><p style={{ marginTop: 24 }}><ButtonLink href="/film">Film a set</ButtonLink></p><CallTeaser /><YourAi /></>;
  return (
    <>
      <p className="headline">{brief.headline}</p>
      <h1 className="hero">{first.title}</h1>
      <p className="lede">{first.body}</p>
      <div className="row" style={{ marginTop: 24 }}><RecAction rec={first} /></div>
      <Why rec={first} limits="h2" />
      <CallTeaser />
      <YourAi />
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

/** Leads to Coach: a decision first, then a new note. One quiet line while nothing is connected, and nothing when there is no news. */
function YourAi() {
  const ai = useResource("ai", api.ai).data;
  if (!ai) return null;
  if (!ai.connections.length && !ai.notes.length) return <p className="quiet your-ai">Ask your own Claude or ChatGPT about your sets. <Link href="/coach">See how</Link></p>;
  return <News notes={ai.notes} />;
}

function News({ notes }: { notes: CoachNote[] }) {
  const edits = suggestedEdits(useResource("proposals", api.proposals).data ?? []);
  const tests = suggestedTests(useResource("experiments", api.experiments).data ?? []);
  const waiting = [...edits, ...tests];
  const { measure } = useUnits();
  const note = newestFirst(notes)[0];
  const text = waiting.length === 1 ? `${theApp(waiting[0]!.suggested_by!, undefined, true)} suggested ${edits.length ? "a routine edit" : "a test"}. You decide.`
    : waiting.length ? `${waiting.length} suggestions wait for your decision.`
      : note && isUnseen(notes, notesSeen()) ? `New note from ${theApp(note.author, note.author_kind)}: ${quoted(inPlainText(note.title, note.evidence, measure))}` : null;
  return text && <p className="your-ai"><Link href="/coach"><span>{text}</span><Icon name="next" width={18} height={18} /></Link></p>;
}

const SUPPORT = (c: number) => (c >= 0.7 ? "Strong support in your data" : c >= 0.4 ? "Moderate support in your data" : "Weak support in your data");

function Why({ rec, limits }: { rec: Recommendation; limits?: "h2" }) {
  return (
    <details className="why">
      <summary><span>Why this</span>{rec.kind !== "log_better" && rec.evidence.length > 0 && <span className="quiet">{SUPPORT(rec.confidence)}</span>}</summary>
      <EvidenceList items={rec.evidence} />
      <Limits items={rec.limits} as={limits} />
    </details>
  );
}

function RecAction({ rec, quiet }: { rec: Recommendation; quiet?: boolean }) {
  const toast = useToast();
  const save = useAction(async () => {
    const draft = rec.experiment!;
    // An AI app may have passed on this very test. Then open that one instead of keeping it twice.
    const same = suggestedTests(await api.experiments()).find((e) => e.source_analysis_id === draft.source_analysis_id && e.question === draft.question);
    const e = same ?? await api.saveExperiment(draft);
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
  if (rec.lift) return <ButtonLink href={`/lift/${rec.lift}`} {...look}>See your {LIFT_NAME[rec.lift].toLowerCase()} history</ButtonLink>;
  return quiet ? null : <Button {...look} onClick={showExercises}>See your exercises</Button>;
}

function showExercises() {
  const heading = document.getElementById("lifts-h");
  heading?.scrollIntoView({ block: "start" });
  heading?.focus({ preventScroll: true });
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

/** For people who train without the three barbell lifts: what their log says about the exercises they do most. */
function OtherExercises() {
  const { weight, weightNumber, weightUnit } = useUnits();
  const recent = useResource("workouts-recent", () => api.workouts(RECENT));
  const amount = (s: TopSet) => (s.weight_kg ? `${weight(s.weight_kg)} × ${s.reps}` : plural(s.reps, "rep"));
  /** What the line shows beyond the first and the last session, which stand next to it. */
  const course = ({ of, points }: LoggedLine) => {
    const values = points.map((p) => p.value), show = (n: number) => (of === "kg" ? weight(n) : plural(n, "rep"));
    const lo = Math.min(...values), hi = Math.max(...values);
    return `${of === "kg" ? "Heaviest set" : "Most reps"} in ${points.length} sessions: ${lo === hi ? `always ${show(lo)}` : `${show(lo)} to ${show(hi)}`}`;
  };
  return (
    <Loaded from={recent} label="Your exercises">
      {(ws) => {
        const most = mostLogged(ws);
        return (
          <>
            {most.length > 0 ? (
              <ul className="lifts logged">
                {most.map(({ id, title, sets }) => {
                  const first = sets[0]!, last = sets.at(-1)!, line = loggedLine(sets);
                  return (
                    <li key={id}>
                      <div>
                        <h3 dir="auto">{title}</h3>
                        <p className="lift-num">
                          <span className="num">{last.weight_kg ? weightNumber(last.weight_kg) : last.reps}<small>{last.weight_kg ? weightUnit : last.reps === 1 ? "rep" : "reps"}</small></span>
                          <span className="quiet">{last.weight_kg ? `× ${last.reps} on` : "on"} {shortDate(last.day)}</span>
                        </p>
                        {line ? <LoggedSparkline points={line.points} label={course(line)} /> : <div className="spark" />}
                        <p className="quiet">{sets.length > 1 ? `${amount(first)} on ${shortDate(first.day)}, first of ${sets.length} sessions` : "One session so far"}</p>
                      </div>
                    </li>
                  );
                })}
              </ul>
            ) : <p className="muted">No sets with a weight or reps in your last {plural(ws.length, "workout")}.</p>}
            <p className="quiet measure-col" style={{ marginTop: 16 }}>Heaviest set per session as logged, nothing estimated, from your last {plural(ws.length, "workout")}. Filming, tests and meet plans cover the barbell squat, bench press and deadlift only. None was recognised in your log. Custom exercises are matched by their English names. <Link href={EXAMPLE_PAGE}>See an example of a filmed set</Link></p>
          </>
        );
      }}
    </Loaded>
  );
}

const PAGE = 8;
const latest = () => api.workouts(PAGE);
function Workouts() {
  const first = useResource("workouts", latest);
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
          <span className="log-title" dir="auto">{w.title}</span>
          <span className="quiet">{plural(sets, "set")}</span>
          <Icon name="down" width={16} height={16} />
        </summary>
        <dl>
          {w.exercises.map((e) => (
            <div key={e.index}>
              <dt dir="auto">{e.title}</dt>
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
