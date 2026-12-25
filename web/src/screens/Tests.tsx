import { useRef, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { Experiment, ExperimentVerdict, RoutineProposal } from "@/contracts";
import { Button, ButtonLink, Chip, Icon, Link, MeasureText, navigate, Notice, Page, useToast } from "@/ui";
import { ArmPlot } from "@/ui/charts/ArmPlot";
import { longDate, shortDate } from "@/ui/dates";
import { formatMeasure, useUnits } from "@/ui/units";
import { chance, LIFT_NAME, plural, PLUS_MINUS, STATUS } from "@/ui/words";
import { list } from "./calls/words";
import { AboutTest } from "./coach/About";
import { quoted, testQuestion, theApp } from "./coach/appName";
import { Suggested } from "./coach/Words";
import { Cautions, ProposalReview, RoutineSheet } from "./RoutineEdit";
import { EvidenceList, Limits, Loaded } from "./shared";

const counts = (e: Experiment) => {
  const n = (arm: string) => (e.observations ?? []).filter((o) => o.arm === arm).length;
  return { baseline: n("baseline"), intervention: n("intervention") };
};

export function TestsScreen() {
  const tests = useResource("experiments", api.experiments);
  const proposals = useResource("proposals", api.proposals);
  return (
    <Page title="Tests">
      <p className="lede" style={{ marginBottom: 32 }}>One change at a time, with the pass mark written down before you start.</p>
      <PendingProposals items={(proposals.data ?? []).filter((p) => p.status === "pending")} />
      <Loaded from={tests} label="Your tests" rows={4}>
        {(xs) => {
          if (!xs.length) {
            return (
              <Notice title="No tests yet" actions={<ButtonLink href="/film" size="sm">Film a set</ButtonLink>}>
                A test starts from evidence. Film a hard set and, if the bar slows in a clear place, you can turn that finding into a test. Today may also suggest one from your log.
              </Notice>
            );
          }
          const group = (title: string, statuses: string[]) => {
            const items = xs.filter((e) => statuses.includes(e.status));
            return items.length > 0 && (
              <section key={title} className="test-group">
                <h2>{title}</h2>
                <ul className="tests">{items.map((e) => <TestRow key={e.id} e={e} />)}</ul>
              </section>
            );
          };
          return <>{group("Ready to read", ["ready_to_read"])}{group("Running", ["running"])}{group("Not started", ["proposed"])}{group("Finished", ["concluded", "abandoned"])}</>;
        }}
      </Loaded>
    </Page>
  );
}

function PendingProposals({ items }: { items: RoutineProposal[] }) {
  if (!items.length) return null;
  return (
    <section className="test-group">
      <h2>Waiting for your decision</h2>
      {items.map((p) => <ProposalReview key={p.id} proposal={p} />)}
    </section>
  );
}

const VERDICT: Record<ExperimentVerdict, string> = { supported: "Your data backs it", not_supported: "Your data does not back it", inconclusive: "Too close to call" };

function TestRow({ e }: { e: Experiment }) {
  const c = counts(e);
  return (
    <li>
      <Link href={`/tests/${encodeURIComponent(e.id)}`}>
        <div>
          <h3>{testQuestion(e)}</h3>
          <p className="quiet">{LIFT_NAME[e.lift]}. {e.status === "proposed" ? `${plural(e.sessions_per_arm, "session")} with the change.` : e.result ? "" : `${c.intervention} of ${e.sessions_per_arm} test sessions done.`}</p>
          {e.suggested_by && <Suggested by={e.suggested_by} />}
        </div>
        {e.result ? <Chip tone="strong">{VERDICT[e.result.verdict]}</Chip> : e.status === "abandoned" ? <Chip>Abandoned</Chip> : <Tally done={c.intervention} of={e.sessions_per_arm} />}
        <Icon name="next" width={18} height={18} />
      </Link>
    </li>
  );
}

function Tally({ done, of }: { done: number; of: number }) {
  return (
    <span className="tally" role="img" aria-label={`${done} of ${of} test sessions`}>
      {Array.from({ length: Math.max(of, done) }, (_, i) => <i key={i} className={i < done ? "on" : ""} />)}
    </span>
  );
}

export function ExperimentScreen({ id }: { id: string }) {
  const tests = useResource("experiments", api.experiments);
  const found = tests.data?.some((e) => e.id === id);
  return (
    <Page title={found ? undefined : "Test"} back={{ href: "/tests", label: "Tests" }}>
      <Loaded from={tests} label="This test" rows={6}>
        {(xs) => {
          const e = xs.find((x) => x.id === id);
          if (e) return <Detail e={e} />;
          return tests.loading ? null : <Notice title="This test no longer exists" actions={<ButtonLink href="/tests" size="sm">All tests</ButtonLink>}>It may have been deleted, or the link belongs to another account.</Notice>;
        }}
      </Loaded>
    </Page>
  );
}

function Detail({ e }: { e: Experiment }) {
  const toast = useToast();
  const { system } = useUnits();
  const [putting, setPutting] = useState(false);
  const [leaving, setLeaving] = useState<"no" | "asking" | "kept">("no");
  const status = useRef<HTMLParagraphElement>(null);
  const act = useAction(async (kind: "start" | "abandon" | "conclude") => {
    const call = { start: api.startExperiment, abandon: api.abandonExperiment, conclude: api.concludeExperiment }[kind];
    await call(e.id);
    invalidate("experiments", "coach");
    status.current?.focus(); // the button just pressed goes away
    if (kind === "start") toast("Test started. Sessions you log from now on count towards it.");
    if (kind === "abandon") toast("Test abandoned. Its observations are kept.");
  });
  const c = counts(e);
  const min = formatMeasure({ value: e.minimum_effect, unit: e.unit }, system);
  const active = e.status === "running" || e.status === "ready_to_read";
  const over = e.status === "concluded" || e.status === "abandoned";
  const theirChange = !!e.suggested_by && !e.evidence?.length;     // no finding of ours led to it: the app chose the change itself
  const canPut = (e.changes ?? []).length > 0 && (e.status === "proposed" || active);
  const placed = (e.applied_to ?? []).map((a) => quoted(a.routine_title));

  return (
    <article className="test">
      <Link href="/tests" className="crumb"><Icon name="back" width={16} height={16} />Tests</Link>
      <header>
        <p className="quiet" ref={status} tabIndex={-1}>{LIFT_NAME[e.lift]}. {STATUS[e.status]}{e.started_on ? `, started ${longDate(e.started_on)}` : ""}.</p>
        <h1 className="hero">{testQuestion(e)}</h1>
        {e.suggested_by && <Suggested by={e.suggested_by} reason={e.suggested_reason} />}
      </header>

      {e.result && (
        <section className="verdict" aria-label="Result">
          <h2>{VERDICT[e.result.verdict]}</h2>
          <dl className="readout">
            <div><dt>Difference, test minus baseline</dt><dd className="big"><MeasureText measure={e.result.effect} signed note={e.result.effect.value == null} /></dd></div>
            <div><dt>Chance the test side is better</dt><dd className="big">{e.result.probability_better != null ? <span className="num">{chance(e.result.probability_better)}</span> : <span className="muted small">Not enough sessions to say</span>}</dd></div>
            <div><dt>Sessions</dt><dd className="big"><span className="num">{e.result.n_baseline}<small>vs</small> {e.result.n_intervention}</span></dd></div>
          </dl>
          {e.result.effect.sigma != null && <p className="quiet">{PLUS_MINUS}</p>}
          <p>{e.result.explanation}</p>
        </section>
      )}

      <div className="test-cols">
        <div className="stack-lg">
          <section aria-labelledby="obs-h">
            <h2 id="obs-h">{over ? "Sessions" : "Sessions so far"}</h2>
            <ArmPlot experiment={e} />
            {(e.observations?.length ?? 0) > 0 && <p className="quiet">Landing past the dashed line is what the test looks for. The final reading also takes out the trend you were already on, so the dots alone do not decide it.</p>}
            {(e.observations?.length ?? 0) > 0 && (
              <details className="why">
                <summary><span>Every value</span></summary>
                <table className="table">
                  <thead><tr><th scope="col">Date</th><th scope="col">Side</th><th scope="col" className="r">{e.metric_label}</th></tr></thead>
                  <tbody>{e.observations!.map((o, i) => {
                    const m = formatMeasure({ value: o.value, unit: e.unit }, system)!;
                    return <tr key={i}><td>{shortDate(o.day)}</td><td>{o.arm === "baseline" ? "Baseline" : "Test"}</td><td className="r num-cell">{m.value} {m.unit}</td></tr>;
                  })}</tbody>
                </table>
              </details>
            )}
          </section>
          {(e.evidence?.length ?? 0) > 0 && (
            <section><h2>Why this test</h2><EvidenceList items={e.evidence!} />{e.source_analysis_id && <Link href={`/film/${e.source_analysis_id}`} className="small">Open the set it came from</Link>}</section>
          )}
          <AboutTest id={e.id} finished={e.status === "concluded"} />
        </div>
        <section className="protocol" aria-labelledby="plan-h">
          <h2 id="plan-h">Fixed before the test began</h2>
          <dl>
            <div><dt>Expectation</dt><dd>{e.hypothesis}</dd></div>
            <div><dt>Baseline</dt><dd><strong>{e.baseline.label}</strong>{e.baseline.instruction}</dd></div>
            <div><dt>Test</dt><dd><strong>{e.intervention.label}</strong>{e.intervention.instruction}{theirChange && <span className="quiet theirs">The change is in the words of {theApp(e.suggested_by!)}, not checked by us.</span>}</dd></div>
            <div><dt>Pass mark</dt><dd>{e.metric_label} has to be {e.higher_is_better ? "higher" : "lower"} by at least <strong className="inline">{min?.value} {min?.unit}</strong> on average, beyond any trend you were already on.</dd></div>
            <div><dt>Length</dt><dd>{plural(e.sessions_per_arm, "session")} with the change. {!over && e.takes} {over ? "It ended with" : "Now at"} {c.baseline} baseline and {c.intervention} test.</dd></div>
          </dl>
          {canPut && <Cautions items={e.cautions} />}
          {canPut && placed.length > 0 && <p className="placed"><Icon name="check" width={18} height={18} /><span>This change is already in {list(placed)}.</span></p>}
          <div className="actions">
            {e.status === "proposed" && <Button block busy={act.busy} onClick={() => void act.run("start")}>Start this test</Button>}
            {e.status === "ready_to_read" && <Button block busy={act.busy} onClick={() => void act.run("conclude")}>Read the result</Button>}
            {canPut && <Button block variant={placed.length ? "quiet" : "secondary"} onClick={() => setPutting(true)}>{placed.length ? "Put it in another routine" : "Put it in my routine"}</Button>}
            {e.status === "running" && <Button block variant="quiet" busy={act.busy} onClick={() => void act.run("conclude")}>Read early</Button>}
            {(active || e.status === "proposed") && (leaving === "asking"
              ? <div className="row"><Button size="sm" variant="danger" busy={act.busy} onClick={() => void act.run("abandon")}>Yes, abandon it</Button><Button size="sm" variant="quiet" autoFocus onClick={() => setLeaving("kept")}>Keep it</Button></div>
              : <Button block variant="quiet" autoFocus={leaving === "kept"} onClick={() => setLeaving("asking")}>Abandon</Button>)}
          </div>
          {e.status === "running" && <p className="quiet">Reading early makes a wrong answer more likely. The result will say how few sessions it rests on.</p>}
          {act.error && <Notice tone="error">{act.error.message}</Notice>}
        </section>
      </div>
      <Limits
        title="How the result is read"
        items={[
          ...(e.result ? [e.result.method] : ["Your baseline trend is carried forward into the test sessions. The gap between that line and what you lifted is then checked against chance by reshuffling your own sessions."]),
          "This is one lifter over a few weeks. Sleep, food and practice change at the same time, so treat a pass as a reason to keep going and not as proof.",
        ]}
      />
      <RoutineSheet open={putting} onClose={() => setPutting(false)} experiment={e} onApplied={() => { setPutting(false); navigate(`/tests/${e.id}`, { replace: true }); }} />
    </article>
  );
}
