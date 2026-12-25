import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Checkbox, Segmented } from "@/ui";
import { videoUrl } from "./api";
import { aspect, drawScene, type Look, makeScene, ON_VIDEO, type Scene, type View } from "./compositor";
import type { Comparison, RecordingAnalysis } from "./contracts.gen";
import { type Pair, StageEngine, type StageStatus } from "./engine";
import { bandColor } from "./panels/color";
import { type Playhead, usePlayhead } from "./playhead";
import { mapTime } from "./timemap";
import { clock, short } from "./words";

const velocityColour = (v: number, lo: number, hi: number) => bandColor(v, lo, hi, "dark");
/** Share of the viewport the picture may take: on a phone the controls stay in view. */
const maxHeight = () => innerHeight * (innerWidth < 900 ? 0.58 : 0.76);

export function Stage({ comparison: cmp, refIndex, analyses, playhead }: {
  comparison: Comparison; refIndex: number; analyses: Record<string, RecordingAnalysis>; playhead: Playhead;
}) {
  const sRef = cmp.subject.ref, rCurve = cmp.references[refIndex]!, map = cmp.maps[refIndex]!;
  const sa = analyses[sRef.recording_id]!, ra = analyses[rCurve.ref.recording_id]!;
  const sRep = sa.reps.find((r) => r.index === sRef.rep), rRep = ra.reps.find((r) => r.index === rCurve.ref.rep);

  const [view, setView] = useState<View>("overlay");
  const [opacity, setOpacity] = useState(0.45);
  const [blend, setBlend] = useState<Look["blend"]>("fade");
  const [paths, setPaths] = useState(true);
  const [speed, setSpeed] = useState(false);
  const [skeleton, setSkeleton] = useState(false);
  const [status, setStatus] = useState<StageStatus>("loading");
  const [attempt, setAttempt] = useState(0);
  const [held, setHeld] = useState(false);
  const [size, setSize] = useState({ w: 0, h: 0 }), [want, setWant] = useState(0.75);

  const vs = useRef<HTMLVideoElement>(null), vr = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null), box = useRef<HTMLDivElement>(null);
  const engine = useRef<StageEngine | null>(null);

  const onset = cmp.earliest;
  const [videos, setVideos] = useState<{ s: HTMLVideoElement; r: HTMLVideoElement } | null>(null);
  useLayoutEffect(() => { setVideos(vs.current && vr.current ? { s: vs.current, r: vr.current } : null); }, []);
  const scene = useMemo<Scene | null>(() => (videos && sRep && rRep ? makeScene(
    { video: videos.s, analysis: sa, rep: sRep, onset: onset?.subject_s ?? null },
    { video: videos.r, analysis: ra, rep: rRep, onset: refIndex === 0 ? onset?.reference_s ?? null : null }, cmp.mirrored) : null),
  [videos, sa, ra, sRep, rRep, onset, refIndex, cmp.mirrored]);

  const live = useRef({ scene, look: null as Look | null, size });
  live.current = { scene, look: { view, opacity, blend, paths, speed, skeleton, velocityColour }, size };
  const paint = useRef((p: Pair | null) => {
    const { scene: sc, look, size: z } = live.current, el = canvas.current, c = el?.getContext("2d");
    if (!p || !sc || !look || !el || !c || !z.w) return;
    const dpr = el.width / z.w;
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawScene(c, z.w, z.h, sc, p.iS, p.iR, look);
  }).current;

  useEffect(() => {
    if (!videos || !scene) return;
    const e = new StageEngine(videos.s, videos.r, sa.track.frames, ra.track.frames, map, playhead,
      (p) => { paint(p); setHeld(p.held); }, setStatus);
    engine.current = e;
    return () => { e.dispose(); engine.current = null; };
    // the map is updated in place below so a mode change keeps the picture
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videos, sa, ra, playhead, attempt, !scene]);
  useEffect(() => { engine.current?.setMap(map); }, [map]);
  useEffect(() => paint(engine.current?.pair ?? null), [scene, view, opacity, blend, paths, speed, skeleton, size, paint]);

  const ratio = scene ? aspect(scene, view, want) : sa.track.video.width / sa.track.video.height;
  useLayoutEffect(() => {
    const fit = () => {
      const el = box.current;
      if (!el) return;
      setWant(Math.round((el.clientWidth / maxHeight()) * 100) / 100);
      const w = Math.min(el.clientWidth, maxHeight() * ratio);
      setSize((o) => (Math.abs(o.w - w) < 0.5 && Math.abs(o.h - w / ratio) < 0.5 ? o : { w, h: w / ratio }));
    };
    fit();
    const ro = new ResizeObserver(fit);
    if (box.current) ro.observe(box.current);
    window.addEventListener("resize", fit);
    return () => { ro.disconnect(); window.removeEventListener("resize", fit); };
  }, [ratio]);
  useEffect(() => {
    const hide = () => { if (document.hidden) playhead.pause(); };
    document.addEventListener("visibilitychange", hide);
    return () => document.removeEventListener("visibilitychange", hide);
  }, [playhead]);

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const hasPose = [sa, ra].some((a) => a.track.frames.some((f) => f.pose));
  const text = `Two lifts, ${view === "overlay" ? "one laid over the other" : "side by side"}. Now: ${cmp.subject.label}. Then: ${rCurve.label}. ${cmp.headline}`;

  return (
    <>
      <div className="gm-stage-box" ref={box}>
        <div className="gm-stage" style={{ width: size.w || "100%", height: size.h || undefined, aspectRatio: size.h ? undefined : ratio }}>
          <video ref={vs} src={videoUrl(sRef.recording_id)} muted playsInline preload="auto" tabIndex={-1} aria-hidden="true" />
          <video ref={vr} src={videoUrl(rCurve.ref.recording_id)} muted playsInline preload="auto" tabIndex={-1} aria-hidden="true" />
          <canvas ref={canvas} role="img" aria-label={text} width={Math.round(size.w * dpr)} height={Math.round(size.h * dpr)}
            onClick={() => playhead.toggle()} />
          <div className={`gm-tag gm-tag-now ${view === "side" ? "gm-tag-narrow" : ""}`}><i /><b>Now</b><span>{short(cmp.subject.label)}</span></div>
          <div className={`gm-tag gm-tag-then ${view === "side" ? "gm-tag-half" : ""}`}><i /><b>Then</b><span>{short(rCurve.label)}</span></div>
          {held && <GhostHeld map={map} playhead={playhead} />}
          {status === "loading" && <div className="gm-stage-note" role="status">Loading frames</div>}
          {status === "error" && (
            <div className="gm-stage-note" role="alert">A video did not load. <button type="button" onClick={() => {
              vs.current?.load(); vr.current?.load(); setStatus("loading"); setAttempt((n) => n + 1);
            }}>Try again</button></div>
          )}
          {!scene && videos && <div className="gm-stage-note" role="alert">The bar was not found at the start of the drive in one of these reps, so they can not be lined up.</div>}
        </div>
      </div>

      <div className="gm-lookbox"><div className="gm-look">
        <Segmented label="Layout" value={view} onChange={setView} options={[{ value: "overlay", label: "Overlay" }, { value: "side", label: "Side by side" }]} />
        {view === "overlay" && (
          <Segmented label="Blend" value={blend} onChange={setBlend} options={[{ value: "fade", label: "Fade" }, { value: "difference", label: "Difference" }]} />
        )}
        {view === "overlay" && blend === "fade" && (
          <label className="gm-range"><span>Ghost</span>
            <input type="range" min={0} max={100} step={5} value={Math.round(opacity * 100)} onChange={(e) => setOpacity(Number(e.target.value) / 100)} aria-label="Ghost opacity" aria-valuetext={`${Math.round(opacity * 100)} percent`} />
            <output className="num">{Math.round(opacity * 100)}%</output>
          </label>
        )}
        <div className="gm-toggles">
          <Checkbox checked={paths} onChange={setPaths}>Bar paths</Checkbox>
          <Checkbox checked={speed} onChange={setSpeed}>Colour by speed</Checkbox>
          {hasPose && <Checkbox checked={skeleton} onChange={setSkeleton}>Body lines (estimated)</Checkbox>}
        </div>
      </div>
      {paths && (
        <ul className="gm-key">
          {speed && scene && <li className="gm-key-speed"><span>Slow</span>{Array.from({ length: 9 }, (_, k) => (
            <i key={k} style={{ background: velocityColour(scene.speed[0] + (k / 8) * (scene.speed[1] - scene.speed[0]), scene.speed[0], scene.speed[1]) }} />
          ))}<span>Fast</span></li>}
          {(sRep?.sticking || rRep?.sticking) && <li><i className="gm-k-stick" style={{ background: ON_VIDEO.slow }} />Sticking region</li>}
          {onset && <li><i className="gm-k-onset" />Difference starts</li>}
          <li><i className="gm-k-dash" />Bar not seen, filled in</li>
          {blend === "difference" && view === "overlay" && <li>Black means both pictures match</li>}
        </ul>
      )}
      {scene && scene.sizeFrom !== "scale" && (
        <p className="quiet">{scene.sizeFrom === "plate" ? "Sizes were matched by the plates, because one clip has no trusted scale." : "Sizes could not be matched. The ghost is shown at its own size."}</p>
      )}
      </div>
    </>
  );
}

function GhostHeld({ map, playhead }: { map: Comparison["maps"][number]; playhead: Playhead }) {
  const { t } = usePlayhead(playhead), m = mapTime(map, t);
  const live = map.held.flatMap((h, k) => (h ? [] : [map.s_t[k]!])), first = live[0], last = live[live.length - 1];
  if (!m.held) return null;
  let said = "Ghost has no matching moment";
  if (first != null && last != null) {
    if (t < first) said = "Ghost has not started"; else if (t > last) said = "Ghost has finished";
    if ((t < first && first - t < 0.05) || (t > last && t - last < 0.05)) return null; // a frame or so is not worth a message
  }
  return <div className="gm-held">{said}<span className="num">{clock(m.t)} s</span></div>;
}
