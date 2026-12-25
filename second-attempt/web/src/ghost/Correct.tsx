import { type KeyboardEvent as RKey, type PointerEvent as RPointer, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, Icon, Notice, NumberField, Segmented, Sheet, Spinner } from "@/ui";
import { ghostApi, message, settled, usePoll, videoUrl } from "./api";
import { Back } from "./Choose";
import type { Recording, RecordingAnalysis } from "./contracts.gen";
import { addRep, answered, type Draft, type EditRep, fromCorrections, isLost, markLost, moveMark, setPoint, toCorrections, toEdit } from "./corrections";
import { seekVideo } from "./engine";
import { frameIndexAt, plateRadius, seekTime } from "./geometry";
import { ON_VIDEO } from "./compositor";
import { go } from "./route";
import { Seeker } from "./seeker";
import { PlateSize } from "./Upload";
import { clock, OUTCOME, plural, REVIEW, short } from "./words";

const draftKey = (id: string) => `gm-draft-${id}`;
const readDraft = (id: string): Draft | null => { try { return JSON.parse(sessionStorage.getItem(draftKey(id)) ?? "null") as Draft | null; } catch { return null; } };
const keepDraft = (id: string, d: Draft | null) => { try { if (d) sessionStorage.setItem(draftKey(id), JSON.stringify(d)); else sessionStorage.removeItem(draftKey(id)); } catch { /* private mode: beforeunload still asks */ } };

/** Loads the analysis, waiting for tracking when it is still running. */
export function Correct({ id }: { id: string }) {
  const { data: rec, error, reload } = usePoll((s) => ghostApi.recording(id, s), (r) => !settled(r), 800);
  const [a, setA] = useState<RecordingAnalysis | null>(null);
  const [fail, setFail] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const done = rec && settled(rec);
  useEffect(() => {
    if (!done || rec.status === "failed" || saved) return;
    let on = true;
    ghostApi.analysis(id).then((x) => on && setA(x), (e) => on && setFail(message(e)));
    return () => { on = false; };
  }, [done, rec?.status, id, saved]);
  useEffect(() => { if (saved && done && rec.status !== "failed") setTimeout(() => go({ page: "library" }, true), 600); }, [saved, done, rec?.status]);

  if (a && !saved) return <Editor a={a} onSaved={() => { setSaved(true); setA(null); reload(); }} />;
  const bad = error?.message ?? fail ?? (rec?.status === "failed" ? rec.error ?? "This video could not be tracked." : null);
  return (
    <div className="gm-page"><Back />
      {bad ? <Notice tone="error" title={saved ? "Tracking with your corrections failed" : "This lift can not be opened"} actions={<Button size="sm" variant="secondary" onClick={() => { setFail(null); setSaved(false); reload(); }}>Try again</Button>}>{bad}</Notice>
        : <Progress rec={rec} saved={saved} />}
    </div>
  );
}

function Progress({ rec, saved }: { rec: Recording | null; saved: boolean }) {
  const p = Math.round((rec?.progress ?? 0) * 100);
  if (!rec) return <div className="gm-wait"><Spinner label="Loading" /></div>;
  if (settled(rec)) return <div className="gm-wait"><Spinner label={saved ? "Corrections applied" : "Loading"} /></div>;
  return <div className="gm-wait gm-status-run"><p role="status">{saved ? "Corrections saved. Tracking again" : "Tracking the bar"}</p><span className="num gm-bigpct">{p}%</span><progress max={100} value={p} aria-label="Tracking progress" /></div>;
}

function Editor({ a, onSaved }: { a: RecordingAnalysis; onSaved: () => void }) {
  const { recording: rec, track } = a, frames = track.frames, meta = track.video;
  const first = useMemo(() => fromCorrections(rec.corrections, rec.meta.plate_diameter_m ?? null), [rec]);
  const [restored] = useState(() => readDraft(rec.id));
  const [draft, setDraft] = useState<Draft>(restored ?? first);
  const [past, setPast] = useState<Draft[]>([]);
  const review = useMemo(() => [...(track.review ?? [])].sort((p, q) => p.start_i - q.start_i), [track.review]);
  const [i, setI] = useState(() => review[0]?.suggested_i ?? 0);
  const [placing, setPlacing] = useState<"plate" | "quad">("plate");
  const [state, setState] = useState<{ busy: boolean; error?: string }>({ busy: false });
  const [leaving, setLeaving] = useState(false);
  const dirty = JSON.stringify(draft) !== JSON.stringify(first);

  useEffect(() => { keepDraft(rec.id, dirty ? draft : null); }, [draft, dirty, rec.id]);
  useEffect(() => {
    if (!dirty) return;
    const ask = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [dirty]);

  const change = useCallback((f: (d: Draft) => Draft, remember = true) => setDraft((d) => {
    const n = f(d);
    if (remember && n !== d) setPast((p) => [...p.slice(-99), d]);
    return n;
  }), []);
  const undo = () => setPast((p) => { const d = p[p.length - 1]; if (d) setDraft(d); return p.slice(0, -1); });
  const move = useCallback((to: number) => setI(Math.max(0, Math.min(frames.length - 1, to))), [frames.length]);
  const save = async () => {
    setState({ busy: true });
    try { await ghostApi.correct(rec.id, toCorrections(draft)); keepDraft(rec.id, null); onSaved(); } catch (e) { setState({ busy: false, error: message(e) }); }
  };

  const f = frames[i], mine = draft.points.find((p) => p.i === i), lost = isLost(draft, i);
  const spot = mine ?? (f && f.x != null && f.y != null ? { x: f.x, y: f.y } : null);
  const open = review.filter((s) => !answered(draft, s)), span = review.find((s) => i >= s.start_i && i <= s.end_i);
  const next = open.find((s) => s.suggested_i > i) ?? open.find((s) => s !== span) ?? null;
  const halfQuad = draft.quad.length > 0 && (draft.quad.length < 4 || !draft.quadSize[0] || !draft.quadSize[1]);

  return (
    <div className="gm-page gm-correct">
      <Back onClick={() => (dirty ? setLeaving(true) : go({ page: "library" }))} />
      <header><h1>Correct the tracking</h1><p className="muted">{short(rec.meta.label)}{rec.is_demo ? ", synthetic demo" : ""}</p></header>
      {restored && <Notice>Your unsaved corrections from before are back.</Notice>}
      <div className="gm-fix">
        <Picture {...{ rec, frames, i, move, meta, spot, lost, manual: !!mine, placing }} quad={draft.quad} radius={f?.sy ?? plateRadius(track)}
          place={(p, begin) => placing === "quad"
            ? change((d) => (begin && d.quad.length < 4 ? { ...d, quad: [...d.quad, [p.x, p.y]] } : d.quad.length ? { ...d, quad: [...d.quad.slice(0, -1), [p.x, p.y]] } : d), begin)
            : change((d) => setPoint(d, { i, x: p.x, y: p.y, radius: mine?.radius ?? null }), begin)} />
        <div className="gm-fix-side">
          <section className="gm-ask" aria-live="polite">
            {span && !answered(draft, span) ? <><h2>{REVIEW[span.reason]}</h2><p>{span.reason === "boundary" ? "Check the rep marks below." : "Tap the centre of the plate, then fine-tune with the arrow keys."}</p></>
              : mine ? <h2>Centre set on this frame</h2> : lost ? <h2>Marked as not visible</h2> : open.length ? <h2>{plural(open.length, "spot")} left to check</h2>
                : <h2>{review.length ? "All spots checked" : "Tracking looked fine"}</h2>}
            {!span && !mine && !open.length && <p>You can still move to any frame and tap the plate centre.</p>}
            <div className="row">
              <Button size="sm" variant="secondary" disabled={!spot || !!mine || lost} onClick={() => spot && change((d) => setPoint(d, { i, x: spot.x, y: spot.y }))}>Position is right</Button>
              <Button size="sm" variant="secondary" disabled={lost} onClick={() => change((d) => (span ? markLost(d, span.start_i, span.end_i) : markLost(d, i, i)))}>Bar not visible here</Button>
              <Button size="sm" variant="quiet" disabled={!past.length} onClick={undo}>Undo</Button>
            </div>
            {next && <Button onClick={() => move(next.suggested_i)}>Next spot<Icon name="next" /></Button>}
          </section>
          <Reps {...{ a, draft, change, i }} seek={(t) => move(frameIndexAt(frames, t))} />
          <section><h2>Scale</h2><PlateSize value={draft.plate} onChange={(plate) => change((d) => ({ ...d, plate }))} /></section>
          <details onToggle={(e) => setPlacing(e.currentTarget.open ? "quad" : "plate")}><summary>Camera angle, optional</summary>
            <div className="stack">
              <p className="small muted">Mark four corners of an upright rectangle in the plane of the bar path: top left, top right, bottom right, bottom left. Then enter its real size.</p>
              <p className="small" role="status">{draft.quad.length < 4 ? `Tap corner ${draft.quad.length + 1} of 4 in the picture.` : "All four corners are set."} {draft.quad.length > 0 && <Button size="sm" variant="quiet" onClick={() => change((d) => ({ ...d, quad: [] }))}>Clear corners</Button>}</p>
              <div className="gm-two">{(["Width", "Height"] as const).map((l, k) => (
                <NumberField key={l} label={l} unit="cm" min={1} max={1000} value={draft.quadSize[k] == null ? null : Math.round(draft.quadSize[k]! * 1000) / 10}
                  onChange={(v) => change((d) => { const q: Draft["quadSize"] = [...d.quadSize]; q[k] = v == null ? null : v / 100; return { ...d, quadSize: q }; })} />
              ))}</div>
              {halfQuad && <p className="small gm-caution">This is used only with four corners and both sizes.</p>}
            </div>
          </details>
          {state.error && <Notice tone="error" title="Not saved">{state.error} Your corrections are still here.</Notice>}
          <div className="gm-save"><Button disabled={!dirty} busy={state.busy} onClick={save}>Save and track again</Button><span className="quiet">{dirty ? "Not saved yet" : "No changes"}</span></div>
        </div>
      </div>
      <Sheet open={leaving} onClose={() => setLeaving(false)} title="Leave without saving?">
        <div className="stack"><p>Your corrections have not been saved.</p><div className="row">
          <Button busy={state.busy} onClick={() => { setLeaving(false); void save(); }}>Save</Button>
          <Button variant="danger" onClick={() => { keepDraft(rec.id, null); go({ page: "library" }); }}>Discard corrections</Button>
          <Button variant="secondary" onClick={() => setLeaving(false)}>Keep editing</Button></div></div>
      </Sheet>
    </div>
  );
}

function Picture({ rec, frames, i, move, meta, spot, manual, lost, radius, place, quad, placing }: {
  rec: Recording; frames: RecordingAnalysis["track"]["frames"]; i: number; move: (i: number) => void; meta: { width: number; height: number };
  spot: { x: number; y: number } | null; manual: boolean; lost: boolean; radius: number | null; quad: [number, number][]; placing: "plate" | "quad";
  place: (p: { x: number; y: number }, begin: boolean) => void;
}) {
  const video = useRef<HTMLVideoElement>(null), canvas = useRef<HTMLCanvasElement>(null), loupe = useRef<HTMLCanvasElement>(null);
  const seeker = useRef<Seeker<number> | null>(null), drag = useRef(false);
  const [shown, setShown] = useState(-1), [bad, setBad] = useState(false);
  const [w, setW] = useState(0);
  useEffect(() => {
    const v = video.current!;
    const s = new Seeker<number>((k) => seekVideo(v, seekTime(frames, k)), (k) => { setShown(k); setBad(false); }, () => setBad(true));
    seeker.current = s;
    return () => s.cancel();
  }, [frames]);
  useEffect(() => { seeker.current?.request(i); }, [i, frames]);
  useEffect(() => {
    const el = canvas.current!, ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el); return () => ro.disconnect();
  }, []);
  const mark = placing === "quad" ? (quad.length ? { x: quad[quad.length - 1]![0], y: quad[quad.length - 1]![1] } : null) : spot;
  useEffect(() => {
    const el = canvas.current, c = el?.getContext("2d"), v = video.current, lc = loupe.current?.getContext("2d");
    if (!c || !v || !w || shown !== i || v.seeking) return;
    const dpr = Math.min(2, devicePixelRatio || 1), k = (w * dpr) / meta.width;
    el!.width = Math.round(w * dpr); el!.height = Math.round(meta.height * k);
    c.drawImage(v, 0, 0, el!.width, el!.height);
    const colour = manual ? ON_VIDEO.now : ON_VIDEO.slow;
    c.lineWidth = 2 * dpr;
    if (spot && !lost && placing === "plate") {
      c.strokeStyle = colour; c.setLineDash(manual ? [] : [6 * dpr, 6 * dpr]);
      if (radius) { c.beginPath(); c.arc(spot.x * k, spot.y * k, radius * k, 0, 7); c.stroke(); }
      c.setLineDash([]); cross(c, spot.x * k, spot.y * k, 12 * dpr);
    }
    if (quad.length && placing === "quad") {
      c.strokeStyle = ON_VIDEO.fast; c.beginPath();
      quad.forEach(([x, y], n) => (n ? c.lineTo(x * k, y * k) : c.moveTo(x * k, y * k)));
      if (quad.length === 4) c.closePath();
      c.stroke(); quad.forEach(([x, y]) => cross(c, x * k, y * k, 10 * dpr));
    }
    if (lc && mark) {
      const L = lc.canvas, z = 4 * k, sw = L.width / z;
      lc.fillStyle = "#050606"; lc.fillRect(0, 0, L.width, L.height); lc.imageSmoothingEnabled = false;
      lc.drawImage(v, mark.x - sw / 2, mark.y - sw / 2, sw, sw, 0, 0, L.width, L.height);
      lc.strokeStyle = colour; lc.lineWidth = 2; cross(lc, L.width / 2, L.height / 2, L.width / 2);
    }
  });
  const at = (e: RPointer<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const lim = (v: number, m: number) => Math.round(Math.max(0, Math.min(m, v)) * 2) / 2;
    return { x: lim(((e.clientX - r.left) / r.width) * meta.width, meta.width), y: lim(((e.clientY - r.top) / r.height) * meta.height, meta.height) };
  };
  const key = (e: RKey) => {
    if (e.key === "," || e.key === ".") { e.preventDefault(); move(i + (e.key === "," ? -1 : 1)); return; }
    const d = ({ ArrowLeft: [-0.5, 0], ArrowRight: [0.5, 0], ArrowUp: [0, -0.5], ArrowDown: [0, 0.5] } as Record<string, [number, number]>)[e.key];
    if (!d || !mark) return;
    e.preventDefault();
    const s = e.shiftKey ? 10 : 1;
    // a nudge moves an existing corner, never adds one
    place({ x: mark.x + d[0] * s, y: mark.y + d[1] * s }, placing === "plate");
  };
  return (
    <div className="gm-pic">
      <div className="gm-pic-frame" style={{ ["--gm-ar" as string]: meta.width / meta.height, aspectRatio: `${meta.width}/${meta.height}`, maxWidth: `calc(66vh * ${meta.width / meta.height})` }}>
        <video ref={video} src={videoUrl(rec.id)} muted playsInline preload="auto" tabIndex={-1} aria-hidden="true" />
        <canvas ref={canvas} tabIndex={0} role="application" aria-label={`Frame ${i + 1} of ${frames.length}. ${lost ? "Bar marked as not visible." : spot ? `Plate centre at ${spot.x.toFixed(1)}, ${spot.y.toFixed(1)} pixels.` : "No plate centre."} Arrow keys move it by half a pixel.`}
          onKeyDown={key}
          onPointerDown={(e) => { if (shown !== i) return; e.currentTarget.setPointerCapture(e.pointerId); drag.current = true; e.currentTarget.focus({ preventScroll: true }); place(at(e), true); }}
          onPointerMove={(e) => { if (drag.current) place(at(e), false); }} onPointerUp={() => { drag.current = false; }} onPointerCancel={() => { drag.current = false; }} />
        {mark && !lost && <div className={`gm-loupe ${mark.x < meta.width / 2 ? "gm-loupe-r" : ""}`}><canvas ref={loupe} width={240} height={240} aria-hidden="true" /></div>}
        {bad ? <div className="gm-stage-note" role="alert">The video did not load.</div> : shown !== i && <div className="gm-stage-note">Loading frame</div>}
      </div>
      <div className="gm-frame-nav">
        <Button size="sm" variant="secondary" onClick={() => move(i - 1)} aria-label="Back one frame">−1</Button>
        <input type="range" min={0} max={frames.length - 1} value={i} onChange={(e) => move(Number(e.target.value))} aria-label="Frame" aria-valuetext={`Frame ${i + 1}, ${clock(frames[i]?.t ?? 0)} seconds`} />
        <Button size="sm" variant="secondary" onClick={() => move(i + 1)} aria-label="Forward one frame">+1</Button>
        <output className="num">{clock(frames[i]?.t ?? 0)} s</output>
      </div>
    </div>
  );
}
function cross(c: CanvasRenderingContext2D, x: number, y: number, r: number) {
  c.beginPath(); c.moveTo(x - r, y); c.lineTo(x - r * 0.25, y); c.moveTo(x + r * 0.25, y); c.lineTo(x + r, y);
  c.moveTo(x, y - r); c.lineTo(x, y - r * 0.25); c.moveTo(x, y + r * 0.25); c.lineTo(x, y + r); c.stroke();
}

const MARK = { eccentric: "start of descent", pause: "start of pause", concentric: "start of drive" };

/** Height over time with draggable phase marks. */
function Reps({ a, draft, change, i, seek }: { a: RecordingAnalysis; draft: Draft; change: (f: (d: Draft) => Draft, remember?: boolean) => void; i: number; seek: (t: number) => void }) {
  const { motion: m, track, reps: found } = a, svg = useRef<SVGSVGElement>(null);
  const [w, setW] = useState(340), [note, setNote] = useState<string | null>(null);
  const H = 132, end = Math.max(track.video.duration_s, m.t[m.t.length - 1] ?? 0), auto = useMemo(() => found.map(toEdit), [found]);
  const reps = draft.reps ?? auto, top = Math.max(1e-6, ...m.y);
  useEffect(() => { const ro = new ResizeObserver(([e]) => e && setW(Math.max(200, e.contentRect.width))); ro.observe(svg.current!); return () => ro.disconnect(); }, []);
  const x = (t: number) => (t / end) * w, y = (v: number) => H - 14 - (v / top) * (H - 34);
  const d = (seen: boolean) => m.t.map((t, k) => (k && (m.observed[k] && m.observed[k - 1]) === seen ? `M${x(m.t[k - 1]!).toFixed(1)} ${y(m.y[k - 1]!).toFixed(1)}L${x(t).toFixed(1)} ${y(m.y[k]!).toFixed(1)}` : "")).join("");
  const edit = (f: (r: EditRep[]) => EditRep[], remember = true) => change((dr) => ({ ...dr, reps: f(dr.reps ?? auto) }), remember);
  const time = (e: RPointer) => { const r = svg.current!.getBoundingClientRect(); return Math.max(0, Math.min(end, ((e.clientX - r.left) / r.width) * end)); };
  const drag = useRef(false), now = track.frames[i]?.t ?? 0, fr = 1 / (track.video.fps || 30);
  const set = (r: number, k: number, t: number, remember: boolean) => { edit((rs) => moveMark(rs, r, k, t, end), remember); seek(t); };
  return (
    <section className="gm-reps-edit"><h2>Reps</h2><p className="small muted">Bar height over time. Drag a mark to move the start or end of a phase.</p>
      <svg ref={svg} width="100%" height={H} viewBox={`0 0 ${w} ${H}`} role="group" aria-label="Rep marks" onPointerDown={(e) => { if (e.target === e.currentTarget || (e.target as Element).tagName !== "rect") seek(time(e)); }}>
        {reps.map((r, n) => { const k = r.phases.indexOf("concentric"); return <g key={n}>
          <path d={`M${x(r.marks[0]!)} ${H - 14}H${x(r.marks.at(-1)!)}`} className="gm-s-rep" /><path d={`M${x(r.marks[k]!)} ${H - 14}H${x(r.marks[k + 1]!)}`} className="gm-s-drive" />
          <text x={(x(r.marks[0]!) + x(r.marks.at(-1)!)) / 2} y={H - 1} textAnchor="middle">{n + 1}</text></g>; })}
        <path d={d(true)} className="gm-s-line" /><path d={d(false)} className="gm-s-line gm-s-gap" />
        <path d={`M${x(now)} 0V${H - 14}`} className="gm-s-now" />
        {reps.map((r, n) => r.marks.map((t, k) => (
          <g key={`${n}.${k}`} className="gm-s-mark" role="slider" tabIndex={0} aria-label={`Rep ${n + 1}, ${r.phases[k] ? MARK[r.phases[k]!] : "end"}`} aria-valuemin={0} aria-valuemax={end} aria-valuenow={t} aria-valuetext={`${clock(t)} seconds`}
            onKeyDown={(e) => { const s = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0; if (s) { e.preventDefault(); set(n, k, t + s * fr * (e.shiftKey ? 10 : 1), true); } }}
            onPointerDown={(e) => { e.stopPropagation(); e.currentTarget.setPointerCapture(e.pointerId); drag.current = true; set(n, k, t, true); }}
            onPointerMove={(e) => { if (drag.current) set(n, k, time(e), false); }} onPointerUp={() => { drag.current = false; }} onPointerCancel={() => { drag.current = false; }}>
            <rect x={x(t) - 14} y={0} width={28} height={H - 14} /><path d={`M${x(t)} 12V${H - 14}`} /><circle cx={x(t)} cy={10} r={6} /></g>
        )))}
      </svg>
      <ul className="gm-rep-list">{reps.map((r, n) => (
        <li key={n}><span>Rep <b className="num">{n + 1}</b></span>
          <Segmented label={`Rep ${n + 1} result`} value={r.outcome} onChange={(outcome) => edit((rs) => rs.map((q, k) => (k === n ? { ...q, outcome } : q)))} options={(["completed", "failed", "uncertain"] as const).map((v) => ({ value: v, label: OUTCOME[v] }))} />
          <button type="button" className="icon-btn" aria-label={`Remove rep ${n + 1}`} onClick={() => edit((rs) => rs.filter((_, k) => k !== n))}><Icon name="trash" /></button></li>
      ))}</ul>
      <div className="row"><Button size="sm" variant="secondary" onClick={() => { const r = addRep(reps, now, end, a.recording.meta.lift); setNote(r ? null : "There is no room for a rep at this moment. Move to a free part first."); if (r) edit(() => r); }}>Add a rep here</Button>
        {draft.reps && <Button size="sm" variant="quiet" onClick={() => change((dr) => ({ ...dr, reps: null }))}>Use detected reps</Button>}</div>
      {note && <p className="small gm-caution" role="status">{note}</p>}
    </section>
  );
}
