import { useEffect, useMemo, useRef, useState } from "react";
import { Button, Notice, Segmented, Spinner } from "@/ui";
import { ghostApi, message } from "./api";
import { Back } from "./Choose";
import type { CompareRequest, Comparison, RecordingAnalysis, SyncMode } from "./contracts.gen";
import { BarPaths, DifferenceTable, DivergenceHeatmap, DivergenceSummary, JointPanel, MotionGraphs, StickingPanel } from "./panels";
import { Playhead } from "./playhead";
import { go } from "./route";
import { Stage } from "./Stage";
import { Transport } from "./Transport";
import { CHANNEL, clock, KINDS, MODES, short } from "./words";

interface Loaded { cmp: Comparison; analyses: Record<string, RecordingAnalysis>; request: CompareRequest }

export function Compare({ request }: { request: CompareRequest }) {
  const [got, setGot] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [turn, setTurn] = useState(0);
  const [refIndex, setRefIndex] = useState(0);
  const key = JSON.stringify(request);
  const last = useRef<Loaded | null>(null);
  last.current = got;

  useEffect(() => {
    const c = new AbortController(), req = JSON.parse(key) as CompareRequest;
    setBusy(true); setError(null);
    const load = async (): Promise<Loaded> => {
      const [cmp, sa] = await Promise.all([ghostApi.compare(req, c.signal), ghostApi.analysis(req.subject.recording_id)]);
      const ids = [...new Set(cmp.references.map((r) => r.ref.recording_id))].filter((x) => x !== req.subject.recording_id);
      const rest = await Promise.all(ids.map((x) => ghostApi.analysis(x)));
      return { cmp, request: req, analyses: Object.fromEntries([[req.subject.recording_id, sa], ...ids.map((x, k) => [x, rest[k]!])]) };
    };
    load().then((x) => { if (!c.signal.aborted) { setGot(x); setBusy(false); setRefIndex((k) => (k < x.cmp.references.length ? k : 0)); } }, (e) => {
      if (c.signal.aborted) return;
      setBusy(false);
      const old = last.current;
      const name = MODES.find((m) => m.value === req.mode)?.label;
      const sameReps = old && JSON.stringify([old.request.subject, old.request.references]) === JSON.stringify([req.subject, req.references]);
      setError(sameReps ? `${name} is not possible here. ${message(e)}` : message(e));
      if (!sameReps) setGot(null);
    });
    return () => c.abort();
  }, [key, turn]);

  const subject = got?.cmp.subject.ref, rep = subject && got.analyses[subject.recording_id]?.reps.find((r) => r.index === subject.rep);
  const from = rep?.start_s, to = rep?.end_s;
  // a new sync mode keeps the same playhead: only the subject rep decides it
  const playhead = useMemo(() => (from != null && to != null ? new Playhead(from, to) : null), [subject?.recording_id, subject?.rep, from, to]);
  useEffect(() => () => playhead?.pause(), [playhead]);

  const again = <Button size="sm" variant="secondary" onClick={() => go({ page: "choose", subject: request.subject })}>Choose other reps</Button>;
  if (!got || !playhead) {
    return (
      <div className="gm-page"><Back onClick={() => go({ page: "choose", subject: request.subject })}>Choose reps</Back>
        {error ? <Notice tone="error" title="These reps can not be compared" actions={<>{again}<Button size="sm" variant="quiet" onClick={() => setTurn((n) => n + 1)}>Try again</Button></>}>{error}</Notice>
          : <div className="gm-wait"><Spinner label="Lining up the two reps" /></div>}
      </div>
    );
  }
  const { cmp, analyses } = got, props = { comparison: cmp, analyses, playhead }, k = Math.min(refIndex, cmp.references.length - 1);
  const mode = busy ? request.mode : cmp.mode, on = cmp.earliest;
  const demo = Object.values(analyses).some((a) => a.recording.is_demo);
  const issues = [...new Set(Object.values(analyses).flatMap((a) => (a.track.issues ?? []).filter((i) => i.severity !== "info").map((i) => `${a.recording.meta.label}: ${i.message}`)))];
  const review = Object.values(analyses).filter((a) => a.recording.status === "needs_review");

  return (
    <div className="gm-page gm-compare" aria-busy={busy}>
      <div className="gm-bar"><Back onClick={() => go({ page: "choose", subject: request.subject })}>Choose reps</Back><span className="quiet">{KINDS.find((x) => x.value === cmp.kind)?.label}{demo ? ". Synthetic demo" : ""}</span></div>
      <header className="gm-headline">
        <h1>{cmp.headline}</h1>
        {on ? (
          <div className="gm-first"><p className="muted">{on.onset_sigma_s > 0 ? <>That moment is known to within <span className="num">±{clock(on.onset_sigma_s)} s</span>.</> : `First clear difference: ${CHANNEL[on.channel]}.`}</p>
            <Button size="sm" variant="secondary" onClick={() => { playhead.seek(on.subject_s); document.querySelector(".gm-stage")?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); }}>Jump to it</Button></div>
        ) : null}
      </header>
      <div className="gm-arena">
        <div className="gm-stage-col"><Stage comparison={cmp} refIndex={k} analyses={analyses} playhead={playhead} /></div>
        <div className="gm-side">
          <div className="gm-sync">
            <h2>Line up by</h2>
            <Segmented<SyncMode> label="Line up by" block value={mode} onChange={(m) => go({ page: "compare", request: { ...request, mode: m } }, true)} options={MODES.map((m) => ({ value: m.value, label: m.short }))} />
            <p aria-live="polite">{busy ? "Lining up again" : <><b>{MODES.find((m) => m.value === mode)?.label}.</b> {MODES.find((m) => m.value === mode)?.why}</>}</p>
            {error && <Notice tone="warn" actions={request.mode === "reference_band" ? again : undefined}>{error} Still showing {MODES.find((m) => m.value === cmp.mode)?.label.toLowerCase()}.</Notice>}
          </div>
          {cmp.references.length > 1 && (
            <label className="field"><span className="field-label">Ghost on screen</span>
              <select className="select" value={k} onChange={(e) => setRefIndex(Number(e.target.value))}>{cmp.references.map((r, n) => <option key={n} value={n}>{short(r.label)}</option>)}</select></label>
          )}
          <Transport comparison={cmp} refIndex={k} analyses={analyses} playhead={playhead} />
        </div>
      </div>
      {review.map((a) => <Notice key={a.recording.id} tone="warn" title={`Tracking of ${a.recording.meta.label} needs a look`} actions={<Button size="sm" variant="secondary" onClick={() => go({ page: "correct", id: a.recording.id })}>Review tracking</Button>}>Numbers from the uncertain parts may be off.</Notice>)}
      <div className="gm-panels">
        <DivergenceSummary {...props} />
        <MotionGraphs {...props} />
        <BarPaths {...props} />
        <DivergenceHeatmap {...props} />
        <StickingPanel {...props} />
        <JointPanel {...props} />
        <DifferenceTable {...props} />
      </div>
      <section className="gm-limits" aria-labelledby="gm-limits"><h2 id="gm-limits">What this can not tell you</h2>
        <ul>{[...cmp.limits, cmp.unit_reason, ...issues].filter(Boolean).map((l, n) => <li key={n}>{l}</li>)}</ul></section>
    </div>
  );
}
