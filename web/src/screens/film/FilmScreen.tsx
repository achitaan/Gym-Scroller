import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { invalidate, useResource } from "@/api/resource";
import type { Lift, SetAnalysis, TrackedSet } from "@/contracts";
import { Button, Chip, Link, navigate, Notice, NumberField, Page, Segmented, Spinner, useToast, useUnits } from "@/ui";
import type { PlateSeed, TrackProgress } from "@/vision";
import { OUTCOME_LABEL, OutcomeMark } from "@/viz/VelocityTrace";
import { saveClip } from "./clips";
import { EXAMPLE_PAGE } from "./example";
import { MIN_SCALE_SCORE, PlateMarker } from "./PlateMarker";
import { type BarWeight, setLinks, weightFrom, weightOn } from "./setLinks";
import "./film.css";

const LIFTS: { value: Lift; label: string }[] = [{ value: "squat", label: "Squat" }, { value: "bench", label: "Bench" }, { value: "deadlift", label: "Deadlift" }];
const MAX_SECONDS = 180;     // beyond this a phone spends many minutes on one set
const MIN_SECONDS = 1;       // shorter than any rep that starts and ends at rest
const OPENING_MS = 15_000;   // a local file that shows nothing after this long is stuck, not slow

export function FilmScreen() {
  const [file, setFile] = useState<File | null>(null);
  return file ? <Mark key={`${file.name}${file.lastModified}`} file={file} onDiscard={() => setFile(null)} /> : <Pick onFile={setFile} />;
}

function Pick({ onFile }: { onFile: (f: File) => void }) {
  const past = useResource("analyses", api.analyses);
  const input = (label: string, look: string, capture: boolean) => (
    <label className={`btn btn-block ${look}`}>
      {label}
      <input type="file" accept="video/*" capture={capture ? "environment" : undefined} className="visually-hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); }} />
    </label>
  );
  const phone = typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;
  return (
    <Page title="Film a set">
      <div className="film-pick">
        <div className="stack-lg">
          <div className="film-actions">
            {phone && input("Record now", "btn-primary", true)}
            {input("Choose a clip", phone ? "btn-secondary" : "btn-primary", false)}
            <p className="privacy">Your video stays on this phone. Only the tracked numbers are sent.</p>
          </div>
          <PastSets items={past.data} loading={past.loading} />
        </div>
        <Guide />
      </div>
    </Page>
  );
}

function Guide() {
  return (
    <section className="guide" aria-labelledby="guide-h">
      <h2 id="guide-h">What makes a clip measurable</h2>
      <svg viewBox="0 0 360 190" role="img" aria-label="Seen from above: the camera faces the end of the bar, level with it, about three metres away.">
        <rect x="16.5" y="24.5" width="164" height="132" fill="none" stroke="var(--rule-strong)" />
        <g fill="var(--ink)">
          <rect x="26" y="88" width="144" height="5" /><rect x="39" y="62" width="9" height="57" /><rect x="148" y="62" width="9" height="57" />
          <ellipse cx="98" cy="84" rx="31" ry="14" /><circle cx="98" cy="92" r="11" stroke="var(--sunken)" strokeWidth="2" />
        </g>
        <path d="M178 90.500H296" stroke="var(--ink-2)" strokeWidth="1.500" strokeDasharray="6 4" />
        <path d="M300 90.500L176 52M300 90.500L176 129" stroke="var(--rule-strong)" fill="none" />
        <rect x="300" y="72" width="10" height="37" rx="2" fill="var(--ink)" />
        <g fill="var(--ink-2)" fontSize="13"><text x="237" y="82" textAnchor="middle">3 m</text><text x="305" y="130" textAnchor="middle">phone</text><text x="16" y="177">Seen from above</text></g>
      </svg>
      <ol>
        <li><span className="num">1</span><span><strong>Film from the side</strong>Point the camera along the bar, so the plate looks like a circle.</span></li>
        <li><span className="num">2</span><span><strong>Keep the camera still</strong>Use a tripod, or lean the phone on a bench. Camera movement reads as bar movement.</span></li>
        <li><span className="num">3</span><span><strong>Show the whole plate, all the way up and down</strong>The plate is the ruler. Stand back about three metres, at bar height.</span></li>
        <li><span className="num">4</span><span><strong>Film one set</strong>Start before the first rep and stop after the last. Use normal video: slow motion gives wrong speeds.</span></li>
      </ol>
    </section>
  );
}

function PastSets({ items, loading }: { items: SetAnalysis[] | undefined; loading: boolean }) {
  const { weight } = useUnits();
  if (!items) return loading ? <Spinner label="Loading your analysed sets" /> : null;
  if (items.length === 0) {
    return (
      <section className="stack">
        <h2>No clip at hand?</h2>
        <ul className="past">
          <li>
            <Link href={EXAMPLE_PAGE}>
              <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true"><OutcomeMark outcome="failed" r={6.5} /></svg>
              <span><strong>See an example set</strong><span className="quiet"> A squat, last rep missed</span></span>
              <Chip>Synthetic</Chip>
            </Link>
          </li>
        </ul>
      </section>
    );
  }
  return (
    <section className="stack">
      <h2>Analysed sets</h2>
      <ul className="past">
        {items.map((a) => {
          const last = a.reps.at(-1);
          return (
            <li key={a.id}>
              <Link href={`/film/${a.id}`}>
                <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true"><OutcomeMark outcome={last?.outcome ?? "uncertain"} r={6.5} /></svg>
                <span>
                  <strong>{LIFTS.find((l) => l.value === a.lift)!.label}{a.load_kg != null && ` ${weight(a.load_kg)}`}</strong>
                  <span className="quiet"> {a.reps.length} {a.reps.length === 1 ? "rep" : "reps"}{last && `, last ${OUTCOME_LABEL[last.outcome]}`}</span>
                </span>
                {a.is_demo ? <Chip>Synthetic</Chip> : <time className="quiet" dateTime={a.created_at}>{new Date(a.created_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</time>}
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

type PlateChoice = "standard" | "other" | "unknown";
type Job = { stage: "setup" } | { stage: "tracking"; progress: TrackProgress } | { stage: "sending" };

const BROKEN = {
  format: {
    title: "This browser cannot open that clip",
    help: "The file may be damaged, or in a video format this browser does not know. On iPhone, set Settings, Camera, Formats to Most Compatible and film again. Otherwise try another browser.",
  },
  damaged: {
    title: "Part of this clip cannot be read",
    help: "The file is damaged or was only partly copied. Copy it again from the phone that filmed it, then choose the new file.",
  },
  stuck: {
    title: "This clip is not opening",
    help: "Close other apps and choose it again. If it is still in the cloud, download it to this phone first.",
  },
} as const;

const STAGE_TEXT = { loading_models: "Loading the tracker", tracking: "Following the bar", finishing: "Finishing" } as const;

function Mark({ file, onDiscard }: { file: File; onDiscard: () => void }) {
  const toast = useToast();
  const { weightUnit, toDisplay, toKg, weightNumber } = useUnits();
  const [url, setUrl] = useState<string>();
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  const [meta, setMeta] = useState<{ width: number; height: number; duration: number } | null>(null);
  const [ready, setReady] = useState(false);
  const [broken, setBroken] = useState<keyof typeof BROKEN | null>(null);
  const [time, setTime] = useState(0);
  const [mark, setMark] = useState<{ seed: PlateSeed; time: number } | null>(null);
  const [finding, setFinding] = useState(false);
  const [notFound, setNotFound] = useState(false);
  const [downloadMb, setDownloadMb] = useState<number | null>(null);   // null: the detector is already on this phone
  const [trim, setTrim] = useState<{ start: number; end: number } | null>(null);
  const [lift, setLift] = useState<Lift>("squat");
  const [barWeight, setBarWeight] = useState<BarWeight>({ kg: null, from: null });
  const [plate, setPlate] = useState<PlateChoice>("standard");
  const [plateCm, setPlateCm] = useState<number | null>(null);
  const [linkKey, setLinkKey] = useState("");
  const [job, setJob] = useState<Job>({ stage: "setup" });
  const [error, setError] = useState<string | null>(null);
  const finder = useRef<AbortController | null>(null);
  const tracker = useRef<AbortController | null>(null);
  const kept = useRef<{ inputs: string; tracked: TrackedSet } | null>(null);
  const overlay = useRef<HTMLCanvasElement>(null);

  const workouts = useResource("workouts:film", () => api.workouts(30));
  const templates = useResource("templates", api.templates);
  const links = useMemo(() => setLinks(workouts.data ?? [], templates.data ?? [], lift), [workouts.data, templates.data, lift]);
  const link = links.find((l) => l.key === linkKey);
  const loadKg = weightOn(barWeight, link);

  useEffect(() => {
    const u = URL.createObjectURL(file);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  useEffect(() => {
    if (ready || broken) return;
    const timer = setTimeout(() => setBroken("stuck"), OPENING_MS);
    return () => clearTimeout(timer);
  }, [ready, broken]);
  useEffect(() => () => {
    finder.current?.abort();
    tracker.current?.abort();
  }, []);

  const find = useCallback(async (el: HTMLVideoElement) => {
    finder.current?.abort();
    const ctl = new AbortController();
    finder.current = ctl;
    setFinding(true);
    setNotFound(false);
    const at = el.currentTime;
    try {
      const { findPlate } = await import("@/vision");
      const seed = await findPlate(el, ctl.signal);
      if (ctl.signal.aborted) return;
      setDownloadMb(null);
      if (seed) setMark({ seed, time: at });
      else setNotFound(true);
    } catch {
      if (!ctl.signal.aborted) setNotFound(true);
    } finally {
      if (finder.current === ctl) setFinding(false);
    }
  }, []);

  /** Looks for the plate unasked only when that costs no mobile data. */
  const findIfReady = async (el: HTMLVideoElement) => {
    const { plateDetectorReady, PLATE_DETECTOR_BYTES } = await import("@/vision");
    if (await plateDetectorReady()) void find(el);
    else setDownloadMb(Math.round(PLATE_DETECTOR_BYTES / 1e6));
  };

  const stopFinding = () => {
    finder.current?.abort();
    setFinding(false);
    setNotFound(false);
  };
  const tap = async (x: number, y: number) => {
    if (!video || !ready || video.seeking) return;
    stopFinding();
    const { refineTap } = await import("@/vision");
    setMark({ seed: refineTap(video, x, y), time: video.currentTime });
  };
  const seek = (t: number) => {
    if (!video || !meta) return;
    if (finding) stopFinding();
    video.currentTime = Math.min(meta.duration, Math.max(0, t));
    setTime(video.currentTime);
  };

  const range = trim ?? { start: 0, end: meta?.duration ?? 0 };
  const stale = !!mark && Math.abs(mark.time - time) > 0.02;
  const diameterM = plate === "standard" ? 0.45 : plate === "other" && plateCm ? plateCm / 100 : 0;
  const guessed = !!mark && mark.seed.score < MIN_SCALE_SCORE;
  const problem =
    !mark ? "Mark the plate first."
    : mark.time < range.start || mark.time > range.end ? "The plate is marked outside the trimmed part. Mark it on a frame inside it."
    : range.end - range.start < MIN_SECONDS ? "Less than one second is selected. Include the whole set."
    : range.end - range.start > MAX_SECONDS ? "This clip is over three minutes. Trim it to one set."
    : plate === "other" && !plateCm ? "Enter the plate diameter, or choose Not sure."
    : null;

  const start = async () => {
    if (!video || !mark || problem) return;
    stopFinding();
    setError(null);
    const ctl = new AbortController();
    tracker.current = ctl;
    setJob({ stage: "tracking", progress: { stage: "loading_models", fraction: 0 } });
    window.scrollTo(0, 0);
    const seen: { t: number; x: number; y: number }[] = [];
    const inputs = JSON.stringify([lift, mark, diameterM, trim]);
    let sending = false;
    try {
      // A failed upload must not cost the lifter a second read of the same clip.
      if (kept.current?.inputs !== inputs) {
        const { trackSet } = await import("@/vision");
        const tracked = await trackSet({
          video, lift, seed: mark.seed, seedTime: mark.time, plateDiameterM: diameterM, range: trim ?? undefined, signal: ctl.signal,
          onProgress: (p) => {
            setJob({ stage: "tracking", progress: p });
            if (p.bar && p.t != null) seen.push({ t: p.t, x: p.bar.x, y: p.bar.y });
            drawLive(overlay.current, video, seen, p);
          },
        });
        kept.current = { inputs, tracked };
      }
      sending = true;
      setJob({ stage: "sending" });
      const result = await api.analyse({
        tracked: kept.current.tracked, load_kg: loadKg, linked_workout_id: link?.workoutId ?? null, linked_exercise_index: link?.exerciseIndex ?? null, linked_set_index: link?.setIndex ?? null,
      });
      // Storing a large clip can take a while, and it already plays from memory.
      void saveClip(result.id, file).then((stored) => stored || toast("Your browser would not store the clip. It plays until you close this page."));
      invalidate("analyses", "coach", "experiments", "ai");
      if (!ctl.signal.aborted) navigate(`/film/${result.id}`);
    } catch (e) {
      setJob({ stage: "setup" });
      if (ctl.signal.aborted) return;
      const why = e instanceof Error ? e.message : "";
      setError(sending ? `${why} The clip has been read already, so trying again only sends the numbers.`
        : e instanceof Error && e.name === "ClipError" ? why
        : `The bar could not be followed in this clip. ${why} Check that the ring sits on the plate, then try again.`);
    }
  };

  const working = job.stage !== "setup";
  const pickLink = (key: string) => {
    setLinkKey(key);
    setBarWeight(weightFrom(links.find((l) => l.key === key), barWeight));
  };

  return (
    <Page title={working ? "Reading the set" : "Mark the plate"}>
      <div className="film-mark">
        <div className="stack">
          <div className="marker">
            <div className="marker-box" data-ready={ready || undefined} style={meta ? { aspectRatio: `${meta.width} / ${meta.height}`, width: `min(100%, calc(58dvh * ${meta.width / meta.height}))` } : { minHeight: 240 }}>
              <video
                ref={setVideo} src={url} muted playsInline preload="auto" aria-label="Your clip"
                onLoadedMetadata={(e) => {
                  const v = e.currentTarget;
                  // Sound plays without a picture when only the video format is unknown.
                  if (!v.videoWidth) return setBroken("format");
                  setMeta({ width: v.videoWidth, height: v.videoHeight, duration: Number.isFinite(v.duration) ? v.duration : 0 });
                  // iPhones load no picture until the video is played or moved.
                  v.currentTime = 0.001;
                }}
                onDurationChange={(e) => { const d = e.currentTarget.duration; if (Number.isFinite(d)) setMeta((m) => m && { ...m, duration: d }); }}
                onLoadedData={(e) => { setReady(true); void findIfReady(e.currentTarget); }}
                onSeeked={(e) => !working && setTime(e.currentTarget.currentTime)}
                onError={() => setBroken(ready ? "damaged" : "format")}
              />
              {video && meta && ready && !broken && !working && (
                <PlateMarker video={video} width={meta.width} height={meta.height} seed={mark?.seed ?? null} stale={stale} onTap={tap} onChange={(seed) => mark && setMark({ ...mark, seed })} />
              )}
              {working && <canvas ref={overlay} aria-hidden="true" />}
            </div>
          </div>

          {!ready && !broken && <Spinner label="Opening the clip" />}
          {broken && !working && (
            <Notice tone="error" title={BROKEN[broken].title} actions={<Button size="sm" variant="secondary" onClick={onDiscard}>Choose another</Button>}>{BROKEN[broken].help}</Notice>
          )}
          {ready && !broken && !working && meta && meta.duration > 0 && meta.duration < MIN_SECONDS && (
            <Notice tone="error" title="This clip is too short" actions={<Button size="sm" variant="secondary" onClick={onDiscard}>Choose another</Button>}>
              It lasts {meta.duration.toFixed(1)} seconds. Start filming before the first rep and stop after the last.
            </Notice>
          )}

          {meta && ready && !broken && !working && (
            <>
              <div role="status">
                {finding ? <p className="row"><Spinner />Looking for the plate. You can also tap it.</p>
                  : !mark ? <p>{notFound ? "No plate was found in this frame. " : ""}Tap the middle of the plate, or scrub to a frame where the whole plate shows.{downloadMb && !notFound ? ` Or let the app find it: a one-time ${downloadMb} MB download.` : ""}</p>
                  : stale ? <p>The plate is marked at {mark.time.toFixed(1)} s. <button type="button" className="link-btn" onClick={() => seek(mark.time)}>Go back to it</button></p>
                  : guessed ? <p>No clear rim there, so the ring size is a guess. Drag the white handle until the ring sits on the rim, or speeds cannot be given in m/s.</p>
                  : <p>Check that the ring sits on the outer edge of the plate, not on the hub. It sets the scale for every speed. Drag the white handle to resize it.</p>}
              </div>
              <div className="scrub">
                <input type="range" min={0} max={meta.duration} step={1 / 30} value={time} onChange={(e) => seek(Number(e.target.value))} aria-label="Position in the clip" aria-valuetext={`${time.toFixed(1)} seconds`} />
                {trim && <div className="trim-track" aria-hidden="true"><i style={{ left: `${(trim.start / meta.duration) * 100}%`, right: `${100 - (trim.end / meta.duration) * 100}%` }} /></div>}
                <div className="scrub-row">
                  <span className="num" style={{ fontSize: "1.4rem" }}>{time.toFixed(1)}<small>s</small></span>
                  <div className="row">
                    <Button size="sm" variant="quiet" onClick={() => setTrim({ start: time, end: range.end > time ? range.end : meta.duration })}>Start here</Button>
                    <Button size="sm" variant="quiet" disabled={time <= range.start} onClick={() => setTrim({ start: range.start, end: time })}>End here</Button>
                    {trim ? <Button size="sm" variant="quiet" onClick={() => setTrim(null)}>Use all</Button> : <Button size="sm" variant="quiet" disabled={finding} onClick={() => video && find(video)}>Find plate</Button>}
                  </div>
                </div>
                {trim && <p className="quiet">Only {trim.start.toFixed(1)} to {trim.end.toFixed(1)} s will be read.</p>}
              </div>
            </>
          )}
        </div>

        {working ? (
          <div className="stack" role="status" aria-live="polite">
            <span className="num progress-n">{job.stage === "tracking" ? Math.round(job.progress.fraction * 100) : 100}<small>%</small></span>
            <div className="progress" role="progressbar" aria-label="Progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={job.stage === "tracking" ? Math.round(job.progress.fraction * 100) : 100}>
              <i style={{ width: `${job.stage === "tracking" ? job.progress.fraction * 100 : 100}%` }} />
            </div>
            <p>{job.stage === "tracking" ? STAGE_TEXT[job.progress.stage] : "Measuring the reps"}</p>
            <p className="privacy">Your video stays on this phone. Only the tracked numbers are sent.</p>
            {job.stage === "tracking" && <p className="quiet">{job.progress.stage === "loading_models" ? "The first time, this downloads about 23 MB." : "Keep this page open. If the phone locks, reading goes on when you come back."}</p>}
            {job.stage === "tracking" && <div><Button variant="secondary" onClick={() => tracker.current?.abort()}>Cancel</Button></div>}
          </div>
        ) : (
          <form className="film-form" onSubmit={(e) => { e.preventDefault(); void start(); }}>
            <Segmented block label="Lift" value={lift} options={LIFTS} onChange={(l) => { setLift(l); setLinkKey(""); }} />
            {links.length > 0 && (
              <label className="field">
                <span className="field-label">Which logged set is this? (optional)</span>
                <select className="select" value={linkKey} onChange={(e) => pickLink(e.target.value)}>
                  <option value="">Not logged yet</option>
                  {links.map((l) => (
                    <option key={l.key} value={l.key}>
                      {`${new Date(l.day).toLocaleDateString(undefined, { day: "numeric", month: "short" })}, ${l.exerciseTitle}, set ${l.setNumber}: ${l.weightKg == null ? "no weight" : `${weightNumber(l.weightKg)} ${weightUnit}`}${l.reps == null ? "" : ` \u00d7 ${l.reps}`}`}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <NumberField label="Weight on the bar, bar included" unit={weightUnit} value={loadKg == null ? null : Number(toDisplay(loadKg).toFixed(2))} onChange={(v) => setBarWeight({ kg: v == null ? null : toKg(v), from: null })} max={700} />
            <div className="field">
              <span className="field-label">Diameter of the biggest plate</span>
              <Segmented block label="Diameter of the biggest plate" value={plate} options={[{ value: "standard", label: "45 cm" }, { value: "other", label: "Other" }, { value: "unknown", label: "Not sure" }]} onChange={setPlate} />
              <span className="hint">
                {plate === "standard" ? "Full-size plates: 20 and 25 kg, 45 lb, and all bumpers." : plate === "unknown" ? "Without a size there is no scale. You still get reps, timing and path shape, but no speeds in m/s." : "Measure edge to edge."}
              </span>
              {plate === "other" && <NumberField label="Plate diameter" hideLabel unit="cm" value={plateCm} onChange={setPlateCm} min={15} max={60} />}
            </div>
            {error && !broken && <Notice tone="error" title="That did not work">{error}</Notice>}
            <div className="stack">
              <Button type="submit" block disabled={!!problem || !ready || !!broken}>Read this set</Button>
              {problem && ready && !broken && <p className="quiet">{problem}</p>}
              <p className="privacy">Your video stays on this phone. Only the tracked numbers are sent.</p>
              <Button variant="quiet" onClick={onDiscard}>Choose another clip</Button>
            </div>
          </form>
        )}
      </div>
    </Page>
  );
}

const BONES = [[11, 13], [13, 15], [12, 14], [14, 16], [11, 12], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28]] as const;

function drawLive(canvas: HTMLCanvasElement | null, video: HTMLVideoElement, seen: { t: number; x: number; y: number }[], p: TrackProgress) {
  const ctx = canvas?.getContext("2d");
  if (!canvas || !ctx || !video.videoWidth) return;
  // Screen resolution is enough: a 4K canvas would cost 33 MB and be cleared for every frame.
  const dpr = Math.min(2, devicePixelRatio), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const px = video.videoWidth / (canvas.clientWidth || video.videoWidth);
  ctx.setTransform(w / video.videoWidth, 0, 0, h / video.videoHeight, 0, 0);
  ctx.clearRect(0, 0, video.videoWidth, video.videoHeight);
  ctx.lineCap = ctx.lineJoin = "round";
  if (p.pose) {
    ctx.strokeStyle = "rgb(255 255 255 / 0.6)";
    ctx.lineWidth = 2 * px;
    ctx.beginPath();
    for (const [a, b] of BONES) {
      const [j, k] = [p.pose[a], p.pose[b]];
      if (!j || !k || Math.min(j.score, k.score) < 0.5) continue;
      ctx.moveTo(j.x, j.y);
      ctx.lineTo(k.x, k.y);
    }
    ctx.stroke();
  }
  // The tracker walks outwards from the marked frame in both directions, so put the path in time order.
  const path = [...seen].sort((a, b) => a.t - b.t);
  for (const [style, w] of [["rgb(0 0 0 / 0.55)", 7], ["#fff", 3.5]] as const) {
    ctx.strokeStyle = style;
    ctx.lineWidth = w * px;
    ctx.beginPath();
    path.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y)));
    ctx.stroke();
  }
  if (p.bar) {
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 2.5 * px;
    ctx.beginPath();
    ctx.arc(p.bar.x, p.bar.y, p.bar.radius ?? 12 * px, 0, Math.PI * 2);
    ctx.stroke();
  }
}
