import { lazy, type ReactNode, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction, useResource } from "@/api/resource";
import type { Evidence, FailureHypothesis, Measure, QualityIssue, Rep, SetAnalysis } from "@/contracts";
import { finding, subjectOf } from "@/share/card";
import { Button, ButtonLink, Chip, Icon, IconButton, MeasureText, navigate, Notice, Page, Segmented, Sheet, Skeleton, useToast, useUnits } from "@/ui";
import { BarPath, SpeedKey } from "@/viz/BarPath";
import { HearBoth, HearLift } from "@/viz/HearLift";
import { repAt, repSpan, runs, stickingTime, topSpeed } from "@/viz/math";
import { Playhead, usePlayhead } from "@/viz/playhead";
import { RepComparison } from "@/viz/RepComparison";
import { OUTCOME_LABEL, OutcomeMark, VelocityTrace } from "@/viz/VelocityTrace";
import { AboutSet } from "../coach/About";
import { deleteClip, loadClip, saveClip } from "./clips";
import { EXAMPLE } from "./example";
import { type Rate, usePlayer } from "./usePlayer";
import { VideoStage } from "./VideoStage";
import "./film.css";

const Reconstruction = lazy(() => import("@/viz/Reconstruction"));
const ShareSheet = lazy(() => import("@/share/ShareSheet").then((m) => ({ default: m.ShareSheet })));

const LIFT_NAME = { squat: "Squat", bench: "Bench press", deadlift: "Deadlift" } as const;
const BACK = { href: "/film", label: "Film another set" };

export function AnalysisScreen({ id }: { id: string }) {
  const { data, error, reload } = useResource(`analysis:${id}`, () => api.analysis(id));
  if (data) return <Analysis key={data.id} analysis={data} />;
  if (error) {
    return (
      <Page title={error.status === 404 ? "This analysis no longer exists" : "The analysis did not load"} back={BACK}>
        <Notice tone="error" title={error.message} actions={error.status !== 404 && <Button variant="secondary" size="sm" onClick={reload}>Try again</Button>} />
      </Page>
    );
  }
  return (
    <Page>
      <div className="stack" aria-busy="true">
        <span role="status" className="visually-hidden">Loading the analysis</span>
        <Skeleton width="70%" height={40} />
        <Skeleton height={320} />
        <Skeleton height={200} />
      </div>
    </Page>
  );
}

function useWide(): boolean {
  const query = "(min-width: 900px)";
  const [wide, setWide] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const on = () => setWide(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return wide;
}

const repWindow = (r: Rep, end: number) => ({
  start: Math.max(0, repSpan(r).start - 0.2),
  end: Math.min(end, repSpan(r).end + 0.3),
});

interface Clip { sources: { src: string; type?: string }[]; own: boolean }

/** The seeded demo set ships with the synthetic clip it was tracked from. Films a demo user adds have other ids. */
const DEMO_CLIP: Clip = {
  own: false,
  sources: [{ src: "/demo/squat-synthetic.webm", type: "video/webm" }, { src: "/demo/squat-synthetic.mp4", type: "video/mp4" }],
};
const isSeededDemo = (a: SetAnalysis) => a.is_demo === true && (a.id === EXAMPLE || a.id.startsWith("demo-analysis"));

type Pane = "video" | "body" | "path";

function Analysis({ analysis: a }: { analysis: SetAnalysis }) {
  const { weight } = useUnits();
  const toast = useToast();
  const wide = useWide();
  const { trajectory: traj, reps, failure, comparison } = a;
  const example = a.id === EXAMPLE;

  /** The rep the finding is about. */
  const subject = subjectOf(a);
  const stall = useMemo(() => (subject ? stickingTime(traj, subject) : null), [traj, subject]);

  const head = useMemo(() => {
    const first = traj.t[0] ?? 0;
    return new Playhead(first, Math.max(first + 0.01, traj.t.at(-1) ?? a.video.duration_s), stall ?? subject?.concentric.start_s ?? first);
  }, [a, traj, stall, subject]);

  const [selected, setSelected] = useState<number | null>(null);
  const [loop, setLoop] = useState(false);
  const current = usePlayhead(head, (t) => repAt(reps, t)?.index ?? null);
  const focus = reps.find((r) => r.index === (selected ?? current)) ?? subject;
  const chosen = reps.find((r) => r.index === selected) ?? null;
  const span = useMemo(() => (chosen ? repWindow(chosen, head.end) : { start: head.start, end: head.end }), [chosen, head]);

  // undefined while this browser is searched for the clip: its place is kept, so that nothing jumps when it comes
  const [clip, setClip] = useState<Clip | null | undefined>(undefined);
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  const [pane, setPane] = useState<Pane>("video");
  const showBlob = useCallback((b: Blob) => {
    setClip({ sources: [{ src: URL.createObjectURL(b) }], own: true });
    setPane("video");
  }, []);
  useEffect(() => {
    let live = true;
    void loadClip(a.id).then((b) => {
      if (!live) return;
      if (b) showBlob(b);
      else if (isSeededDemo(a)) {
        setClip(DEMO_CLIP);
        setPane("video");
      } else {
        setClip(null);
        setPane(a.reconstruction ? "body" : "path");
      }
    });
    return () => { live = false; };
  }, [a, showBlob]);
  useEffect(() => () => { if (clip?.own) clip.sources.forEach((s) => URL.revokeObjectURL(s.src)); }, [clip]);

  const player = usePlayer({ head, video: wide || pane === "video" ? video : null, window: span, loop });
  const stage = useRef<HTMLElement>(null);
  const jump = useCallback((time: number, rep: number | null) => {
    player.pause();
    setSelected(rep);
    head.set(time);
    stage.current?.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }, [head, player.pause]);
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = strip.current;
    const on = el?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (el && on) el.scrollLeft = on.offsetLeft - (el.clientWidth - on.offsetWidth) / 2;
  }, [selected]);
  const pickRep = (r: Rep | null) => {
    player.pause();
    setSelected(r?.index ?? null);
    if (r) head.set(stickingTime(traj, r) ?? r.concentric.start_s);
    else setLoop(false);
  };

  const [lead, ...others] = reps.length ? failure.hypotheses : [];
  const cause = lead && lead.pattern !== "inconclusive" ? lead : null;
  const [sharing, setSharing] = useState(false);

  const top = topSpeed(traj, reps);
  const { headline, rest } = finding(a);
  // The cause, how open it is and the comparison have their own places on this page.
  const detail = rest.filter((t) => t !== failure.open_because && !(cause && t.toLowerCase().includes(cause.title.toLowerCase())) && !(comparison && t.includes("reference rep"))).join(" ");
  const limits = failure.limits.filter((l) => !a.issues.some((i) => i.message === l));
  const blocking = a.issues.filter((i) => i.severity === "blocking");
  const warnings = a.issues.filter((i) => i.severity === "warn");
  const notes = a.issues.filter((i) => i.severity === "info");
  const seeRep = (n: number) => {
    const r = reps.find((x) => x.index === n);
    if (r) jump(stickingTime(traj, r) ?? r.concentric.start_s, n);
  };
  const panes: { value: Pane; label: string }[] = [
    ...(clip !== null ? [{ value: "video" as const, label: "Video" }] : []),
    ...(a.reconstruction ? [{ value: "body" as const, label: "3D" }] : []),
    ...(focus ? [{ value: "path" as const, label: "Bar path" }] : []),
  ];
  const paneOf: Record<Pane, ReactNode> = {
    video: clip === undefined ? <div className="clip" style={{ aspectRatio: `${a.video.width} / ${a.video.height}` }} aria-busy="true" /> : clip && (
      <VideoStage analysis={a} head={head} sources={clip.sources} onReady={setVideo} onError={() => { setClip(null); setPane(a.reconstruction ? "body" : "path"); toast("This browser cannot play that clip. The measurements are unaffected.", "error"); }} />
    ),
    body: a.reconstruction && (
      <Suspense fallback={<div className="recon" aria-busy="true" />}>
        <Reconstruction analysis={a} head={head} />
      </Suspense>
    ),
    path: focus && <BarPath analysis={a} head={head} rep={focus} height={wide ? 400 : 290} />,
  };
  const hasGaps = runs(traj.tracked, false).length > 0;

  return (
    <Page>
      <header className="find-head">
        <p className="find-meta">
          <span>{LIFT_NAME[a.lift]}</span>
          {a.load_kg != null && <span>{weight(a.load_kg)}</span>}
          <span>{reps.length} {reps.length === 1 ? "rep" : "reps"}</span>
          {!example && <time dateTime={a.created_at}>{new Date(a.created_at).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}</time>}
          {a.is_demo && <Chip tone="strong">{example ? "Example, synthetic lifter" : "Synthetic demo data"}</Chip>}
        </p>
        {subject && !example && <button type="button" className="btn btn-quiet btn-sm share-open" onClick={() => setSharing(true)}>Share</button>}
        <h1>{reps.length ? headline : "No rep was found in this clip"}</h1>
        {reps.length > 0 && detail && <p className="find-detail">{detail}</p>}
        {(cause || stall != null) && (
          <dl className="find-rows">
            {stall != null && subject && (
              <div>
                <dt>{subject.outcome === "failed" ? "Bar stopped" : "Slowest point"}</dt>
                <dd><span>Rep {subject.index}, {stall.toFixed(1)} s</span><Button size="sm" variant="secondary" aria-label="Show the moment" onClick={() => jump(stall, subject.index)}>Show</Button></dd>
              </div>
            )}
            {cause && <div><dt>Points to</dt><dd><span>{cause.title}</span>{failure.open_because && <span className="find-open">{failure.open_because}</span>}</dd></div>}
            {cause && (example ? (
              <div>
                <dt>Your turn</dt>
                <dd><span>Film a set to find your own fix</span><ButtonLink size="sm" href="/film">Film a set</ButtonLink></dd>
              </div>
            ) : <Fix id={a.id} />)}
          </dl>
        )}
        {blocking.map((i) => <Notice key={i.code} tone="warn">{i.message}</Notice>)}
        {warnings.length > 0 && <Warnings issues={warnings} />}
        {reps.length === 0 && <div><ButtonLink href="/film">Film it again</ButtonLink></div>}
      </header>

      {traj.t.length > 1 && (
        <section className="stage" ref={stage} aria-label="Movement, all views on one clock">
          {!wide && panes.length > 1 && <Segmented block label="View" value={pane} options={panes} onChange={setPane} />}
          <div className={`stage-panes stage-panes-${panes.length}`}>
            {(wide ? panes : panes.filter((p) => p.value === pane)).map((p) => <div key={p.value} className={`pane pane-${p.value}`}>{paneOf[p.value]}</div>)}
          </div>

          {reps.length > 0 && (
            <div className="reps" ref={strip} role="group" aria-label="Reps">
              <button type="button" className="rep rep-all" aria-pressed={selected == null} onClick={() => pickRep(null)}><span>Whole set</span></button>
              {reps.map((r) => <RepButton key={r.index} rep={r} pressed={selected === r.index} current={current === r.index} onClick={() => pickRep(r)} />)}
            </div>
          )}

          <VelocityTrace analysis={a} head={head} domain={span} height={wide ? 230 : 190} onScrubStart={player.pause} />
          <Transport head={head} player={player} frame={1 / (a.video.analysed_fps || 30)} loop={loop} setLoop={setLoop} />
          <HearLift analysis={a} head={head} playing={player.playing} />
          <div className="viz stage-key">
            <SpeedKey top={top} />
            {reps.length > 0 && <span><i className="key-rep" />A rep, on the way up</span>}
            {top != null && traj.v_sigma_mps && <span><i className="key-sigma" />One standard deviation around the line</span>}
            {stall != null && <span><i className="key-stick" />Sticking point</span>}
            {hasGaps && <span><i className="key-gap" />Bar not seen</span>}
          </div>
          <ClipNote id={a.id} clip={clip ?? null} onAdd={(f) => { showBlob(f); void saveClip(a.id, f).then((ok) => ok || toast("Your browser would not store the clip. It plays until you close this page.")); }} onRemoved={() => { setClip(null); setVideo(null); setPane(a.reconstruction ? "body" : "path"); }} />
        </section>
      )}

      {lead && (
        <section className="find-section">
          <h2>{lead.pattern === "inconclusive" ? "What this clip can say" : "What the video points to"}</h2>
          <div className="stack-lg">
            <Hypothesis h={lead} lead onRef={seeRep} />
            {cause && <p className="muted">One set cannot prove a cause. {example ? "Only a test in this lifter's own training would show whether the fix helps." : "A test in your own training shows whether the fix helps you."}</p>}
            {others.length > 0 && (
              <details className="more">
                <summary>{others.length} other {others.length === 1 ? "explanation" : "explanations"} considered</summary>
                <div className="stack-lg">
                  {others.map((h) => <Hypothesis key={h.pattern} h={h} onRef={seeRep} />)}
                </div>
              </details>
            )}
          </div>
        </section>
      )}

      {reps.length > 0 && <AboutSet id={a.id} onRep={seeRep} />}

      {comparison && (
        <section className="find-section">
          <h2>Against {comparison.reference_label.charAt(0).toLowerCase() + comparison.reference_label.slice(1)}</h2>
          <div className="stack">
            <p>{comparison.summary}</p>
            {comparison.subject_velocity.some((v) => v != null) && (
              <>
                <RepComparison analysis={a} />
                <HearBoth analysis={a} />
                <p className="quiet">Thin lines join the moments that time warping matched, so a slower rep is compared at the same stage of the lift.</p>
              </>
            )}
          </div>
        </section>
      )}

      {focus && <Facts analysis={a} rep={focus} />}

      {(notes.length > 0 || limits.length > 0) && (
        <section className="find-section">
          <h2>What limits this reading</h2>
          <div className="stack">
            {notes.map((i) => <Notice key={i.code}>{i.message}</Notice>)}
            {limits.length > 0 && <ul className="plain-list">{limits.map((l) => <li key={l}>{l}</li>)}</ul>}
          </div>
        </section>
      )}

      {!example && <DeleteAnalysis id={a.id} />}
      {sharing && <Suspense fallback={null}><ShareSheet open analysis={a} clip={clip ?? null} onClose={() => setSharing(false)} /></Suspense>}
    </Page>
  );
}

/** The one change to test, designed by the server from this set. Nothing is stored until the lifter takes it. */
function Fix({ id }: { id: string }) {
  const draft = useResource(`fix:${id}`, () => api.experimentFromAnalysis(id));
  const take = useAction(api.saveExperiment);
  const start = async () => {
    const e = await take.run(draft.data!);
    if (!e) return;
    invalidate("experiments");
    navigate(`/tests/${e.id}`);
  };
  if (draft.error) {
    const { status, message } = draft.error;
    return <div><dt>Fix to test</dt><dd className={status === 422 ? "find-none" : undefined}>{status === 422 ? "This clip is not enough to build a test on yet." : <><span>{message}</span><Button size="sm" variant="secondary" onClick={draft.reload}>Try again</Button></>}</dd></div>;
  }
  return (
    <div>
      <dt>Fix to test</dt>
      <dd>
        <span>{draft.data ? draft.data.intervention.label : <Skeleton width="6em" />}</span>
        <Button size="sm" disabled={!draft.data} busy={take.busy} onClick={start}>Test a fix</Button>
        {take.error && <Notice tone="error" title="The test was not saved">{take.error.message}</Notice>}
      </dd>
    </div>
  );
}

const WARNING: Record<string, string> = {
  noisy_track: "The track is jittery, so speeds are rough",
  rep_hidden: "A rep may be missing",
  low_coverage: "The plate was hidden for part of the clip",
  scale_implausible: "The plate size looks wrong, so speeds are hidden",
  no_scale: "No scale, so no speeds in m/s",
  camera_motion: "The camera or your stance moved",
  off_axis: "Camera angle",
  short_clip: "The clip is very short",
};

/** What weakens the finding sits right under it: the gist always visible, how to fix it one tap away. */
function Warnings({ issues }: { issues: QualityIssue[] }) {
  return (
    <details className="cautions">
      <summary>
        <Icon name="warn" />
        <span>{[...new Set(issues.map((i) => WARNING[i.code] ?? i.message))].map((w) => <span key={w}>{w}</span>)}</span>
        <Icon name="down" />
      </summary>
      <ul className="plain-list">{issues.map((i) => <li key={i.message}>{i.message}</li>)}</ul>
    </details>
  );
}

function Caveat({ measure }: { measure: Measure | null | undefined }) {
  if (measure?.value == null || !measure.reason) return null;
  return <span className="caveat"><Icon name="warn" width={15} height={15} />{measure.reason}</span>;
}

function RepButton({ rep, pressed, current, onClick }: { rep: Rep; pressed: boolean; current: boolean; onClick: () => void }) {
  const v = rep.mean_velocity;
  return (
    <button type="button" className="rep" aria-pressed={pressed} data-current={current || undefined} onClick={onClick}>
      <span className="visually-hidden">Rep</span>
      <span className="num rep-n">{rep.index}</span>
      <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true"><OutcomeMark outcome={rep.outcome} r={6.5} /></svg>
      <span className="rep-out">{OUTCOME_LABEL[rep.outcome]}</span>
      <span className="rep-v">{v.value == null ? "no speed" : `${v.value.toFixed(2)} m/s`}</span>
    </button>
  );
}

const RATES: { value: Rate; label: string }[] = [{ value: "0.25", label: "\u00bc\u00d7" }, { value: "0.5", label: "\u00bd\u00d7" }, { value: "1", label: "1\u00d7" }];

function Transport({ head, player, frame, loop, setLoop }: { head: Playhead; player: ReturnType<typeof usePlayer>; frame: number; loop: boolean; setLoop: (v: boolean) => void }) {
  const time = usePlayhead(head, (t) => t.toFixed(2));
  const step = (n: number) => {
    player.pause();
    head.set(head.time + n * frame);
  };
  return (
    <div className="transport">
      <div className="transport-main">
        <IconButton label="Back one frame" onClick={() => step(-1)}><svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M17 5v14L8 12zM5 5h2.500v14H5z" /></svg></IconButton>
        <IconButton label={player.playing ? "Pause" : "Play"} className="play" onClick={() => player.setPlaying(!player.playing)}>
          <svg viewBox="0 0 24 24" width="24" height="24" fill="currentColor"><path d={player.playing ? "M6 4.500h4v15H6zM14 4.500h4v15h-4z" : "M7 4l13 8-13 8z"} /></svg>
        </IconButton>
        <IconButton label="Forward one frame" onClick={() => step(1)}><svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M7 5v14l9-7zM16.500 5H19v14h-2.500z" /></svg></IconButton>
        <span className="num clock">{time}<small>s</small></span>
      </div>
      <div className="transport-side">
        <Segmented label="Playback speed" value={player.rate} options={RATES} onChange={player.setRate} />
        <button type="button" className="btn btn-secondary btn-sm loop-btn" aria-pressed={loop} onClick={() => setLoop(!loop)}>Loop</button>
      </div>
    </div>
  );
}

function ClipNote({ id, clip, onAdd, onRemoved }: { id: string; clip: Clip | null; onAdd: (f: File) => void; onRemoved: () => void }) {
  if (clip && !clip.own) return <p className="quiet">This clip was drawn by a program. It shows a synthetic lifter, not a person.</p>;
  return (
    <div className="clip-note">
      {clip ? (
        <>
          <span>The video is stored on this device only.</span>
          <button type="button" className="btn btn-quiet btn-sm" onClick={() => void deleteClip(id).then(onRemoved)}>Remove it</button>
        </>
      ) : (
        <>
          <span>The video is not on this device. Everything here comes from the tracked numbers.</span>
          <label className="btn btn-quiet btn-sm file-btn">
            Add the clip
            <input type="file" accept="video/*" className="visually-hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) onAdd(f); }} />
          </label>
        </>
      )}
    </div>
  );
}

const SOURCE = { video: "Video", hevy: "Hevy log", model: "Estimate" } as const;

function EvidenceList({ title, items, onRef }: { title: string; items: Evidence[]; onRef: (rep: number) => void }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3>{title}</h3>
      <ul className="why-list">
        {items.map((e, i) => {
          const rep = /^rep:(\d+)$/.exec(e.ref ?? "")?.[1];
          return (
            <li key={i}>
              <span className="evidence-src">{SOURCE[e.source]}</span>
              <span>
                {e.text}
                <Caveat measure={e.value} />
                {rep && <button type="button" className="link-btn" onClick={() => onRef(Number(rep))}>See rep {rep}</button>}
              </span>
              {e.value?.value != null && <MeasureText measure={e.value} note={false} className="evidence-val" />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Hypothesis({ h, lead, onRef }: { h: FailureHypothesis; lead?: boolean; onRef: (rep: number) => void }) {
  return (
    <article className="hypothesis">
      <div className="hypothesis-head">
        <h3 className={lead ? "hypothesis-title" : undefined}>{h.title}</h3>
        {h.pattern !== "inconclusive" && <div className="support" role="img" aria-label={`Relative support ${Math.round(h.likelihood * 100)} out of 100`}>
          <span>support</span>
          <i><b style={{ width: `${h.likelihood * 100}%` }} /></i>
        </div>}
      </div>
      <p>{h.explanation}</p>
      <div className="evidence-cols">
        <EvidenceList title={h.pattern === "inconclusive" ? "What is known" : "Points to it"} items={h.evidence} onRef={onRef} />
        <EvidenceList title="Points away from it" items={h.counter_evidence ?? []} onRef={onRef} />
        {h.pattern !== "inconclusive" && !h.counter_evidence?.length && <p className="quiet">Nothing measured in this set speaks against it.</p>}
      </div>
      {lead && h.pattern !== "inconclusive" && <p className="quiet">Support ranks these explanations against each other. It is not a probability.</p>}
    </article>
  );
}

const ANGLE_NAME: Record<string, string> = { knee: "Knee angle, sticking point", hip: "Hip angle, sticking point", elbow: "Elbow angle, sticking point", torso: "Torso angle, sticking point" };

type Row = [string, Measure];

function FactList({ rows }: { rows: Row[] }) {
  return (
    <dl className="facts">
      {rows.map(([name, m]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>
            <MeasureText measure={m} note={false} />
            <Caveat measure={m} />
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Facts({ analysis: a, rep: r }: { analysis: SetAnalysis; rep: Rep }) {
  const rows: Row[] = [
    ["Mean speed up", r.mean_velocity],
    ["Peak speed up", r.peak_velocity],
    ["Speed at the sticking point", r.sticking_velocity],
    ["Height of the sticking point", r.sticking_height],
    ["Range of motion", r.rom],
    ["Largest horizontal drift", r.path_deviation],
    ["Time down", r.eccentric_duration],
    ["Pause", r.pause_duration],
    ["Time up", r.concentric_duration],
    ...(a.lift === "squat" ? [["Depth, hip crease below knee", r.depth] as Row] : []),
    ...Object.entries(r.angles_at_sticking ?? {}).map(([k, m]): Row => [ANGLE_NAME[k] ?? k, m]),
  ];
  const measured = rows.filter(([, m]) => m.value != null && m.basis === "measured");
  const estimated = rows.filter(([, m]) => m.value != null && m.basis !== "measured");
  const missing = rows.filter(([, m]) => m.value == null);
  const reasons = new Map<string, string[]>();
  for (const [name, m] of missing) {
    const why = m.reason ?? "No reason was given.";
    reasons.set(why, [...(reasons.get(why) ?? []), name.toLowerCase()]);
  }
  return (
    <section className="find-section">
      <h2>Measurements</h2>
      <div className="stack-lg">
        <div>
          <h3 className="facts-title">
            Rep {r.index}
            <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true"><OutcomeMark outcome={r.outcome} r={6.5} /></svg>
            <span className="muted">{OUTCOME_LABEL[r.outcome]}</span>
          </h3>
          <p className="quiet facts-basis">Read off the tracked bar. The small figure is one standard deviation.</p>
          <FactList rows={measured} />
          {estimated.length > 0 && (
            <details className="more">
              <summary>{estimated.length} body measurements, estimated by the pose model</summary>
              <FactList rows={estimated} />
            </details>
          )}
          {missing.length > 0 && (
            <ul className="plain-list missing">
              {[...reasons].map(([why, rows]) => <li key={why}><strong>Not measured: {rows.join("; ")}.</strong> {why}</li>)}
            </ul>
          )}
        </div>
        <div>
          <h3 className="facts-title">Whole set</h3>
          <FactList
            rows={[
              ["Speed lost across the set", a.metrics.velocity_loss],
              ["Fastest rep, mean speed", a.metrics.best_mean_velocity],
              ["Variation in range of motion", a.metrics.rom_variability],
              ["Frames where the bar was seen", { value: a.metrics.tracking_coverage * 100, unit: "%", basis: "measured" }],
            ]}
          />
        </div>
      </div>
    </section>
  );
}

function DeleteAnalysis({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const toast = useToast();
  const del = useAction(async () => {
    await api.deleteAnalysis(id);
    await deleteClip(id);
    return true;
  });
  return (
    <section className="find-end">
      <Button variant="quiet" onClick={() => setOpen(true)}>Delete this analysis</Button>
      <Sheet open={open} onClose={() => setOpen(false)} title="Delete this analysis?">
        <div className="stack">
          <p>This removes the measurements from the server and the clip from this device. It cannot be undone.</p>
          {del.error && <Notice tone="error" title={del.error.message} />}
          <div className="row">
            <Button variant="danger" busy={del.busy} onClick={async () => { if (await del.run()) { invalidate(); toast("Analysis deleted."); navigate("/film", { replace: true }); } }}>Delete</Button>
            <Button variant="secondary" onClick={() => setOpen(false)}>Keep it</Button>
          </div>
        </div>
      </Sheet>
    </section>
  );
}
