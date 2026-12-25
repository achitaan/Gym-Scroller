import { type KeyboardEvent as RKey, useEffect, useMemo, useRef } from "react";
import { Button, IconButton, useUnits } from "@/ui";
import type { Comparison, GhostRep, Measure, RecordingAnalysis } from "./contracts.gen";
import { frameIndexAt, lookup, subjectTimeFor } from "./geometry";
import { type Playhead, usePlayhead } from "./playhead";
import { mapTime } from "./timemap";
import { clock } from "./words";

const RATES = [0.1, 0.25, 0.5, 1, 2];
const PHASE = { eccentric: "Down", pause: "Pause", concentric: "Up" } as const;

export const spans = (r: GhostRep) => (["eccentric", "pause", "concentric"] as const)
  .flatMap((name) => { const s = r[name]; return s && s.end_s > s.start_s ? [{ name, ...s }] : []; }).sort((a, b) => a.start_s - b.start_s);

export function stepFrames(p: Playhead, frames: { t: number }[], by: number) {
  const { t } = p.get(), i = Math.min(frames.length - 1, Math.max(0, frameIndexAt(frames, t) + by));
  p.seek((frames[i]?.t ?? t) + 1e-4);
}

export function Transport({ comparison: cmp, refIndex, analyses, playhead }: {
  comparison: Comparison; refIndex: number; analyses: Record<string, RecordingAnalysis>; playhead: Playhead;
}) {
  const { t, playing, rate, start, end, loop } = usePlayhead(playhead);
  const sa = analyses[cmp.subject.ref.recording_id]!, rc = cmp.references[refIndex]!, ra = analyses[rc.ref.recording_id]!, map = cmp.maps[refIndex]!;
  const sRep = sa.reps.find((r) => r.index === cmp.subject.ref.rep)!, rRep = ra.reps.find((r) => r.index === rc.ref.rep)!;
  const frames = sa.track.frames;
  const pct = (x: number) => `${Math.min(100, Math.max(0, ((x - start) / (end - start)) * 100))}%`;
  const m = mapTime(map, t);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
      const el = e.target as HTMLElement;
      if (el.closest?.("input:not(.gm-scrub), select, textarea, [role=slider]")) return;
      if (e.key === " " ) { if (el.closest?.("button, a, summary, input")) return; e.preventDefault(); playhead.toggle(); return; }
      const by = e.key === "ArrowLeft" || e.key === "," || e.key === "<" ? -1 : e.key === "ArrowRight" || e.key === "." || e.key === ">" ? 1 : 0;
      if (!by) return;
      e.preventDefault(); stepFrames(playhead, frames, by * (e.shiftKey ? 10 : 1));
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [playhead, frames]);

  const now = useMemo(() => spans(sRep), [sRep]);
  const then = useMemo(() => spans(rRep).flatMap((s) => {
    const a = subjectTimeFor(map, s.start_s) ?? (s.start_s < (map.r_t[0] ?? 0) ? map.s_t[0] : null), b = subjectTimeFor(map, s.end_s) ?? map.s_t[map.s_t.length - 1];
    return a != null && b != null && b > a ? [{ ...s, a, b }] : [];
  }), [rRep, map]);
  const st = sRep.sticking, on = cmp.earliest;

  return (
    <section className="gm-transport" aria-label="Playback">
      <Readout {...{ cmp, sa, ra, sRep, rRep, t }} rt={m.t} held={m.held} />
      <div className="gm-track">
        <Lane who="now" label="Now" parts={now.map((s) => ({ name: PHASE[s.name], key: s.name, l: pct(s.start_s), r: pct(s.end_s) }))} pct={pct} />
        <Lane who="then" label="Then" parts={then.map((s) => ({ name: PHASE[s.name], key: s.name, l: pct(s.a), r: pct(s.b) }))} pct={pct} />
        <div className="gm-rail">
          {st && <span className="gm-stick" style={{ left: pct(st.start_s), width: `calc(${pct(st.end_s)} - ${pct(st.start_s)})` }} />}
          {on && <span className="gm-onset" style={{ left: pct(on.subject_s) }} />}
          <span className="gm-head" style={{ left: pct(t) }} />
          <input className="gm-scrub" type="range" min={start} max={end} step={0.001} value={t} aria-label="Position in this rep"
            aria-valuetext={`${clock(t - sRep.concentric.start_s)} seconds from the start of the drive`}
            onChange={(e) => playhead.seek(Number(e.target.value))}
            onKeyDown={(e: RKey) => { // same steps as the page, not the browser's own
              const by = e.key === "ArrowLeft" || e.key === "ArrowDown" ? -1 : e.key === "ArrowRight" || e.key === "ArrowUp" ? 1 : 0;
              if (by) { e.preventDefault(); e.stopPropagation(); stepFrames(playhead, frames, by * (e.shiftKey ? 10 : 1)); }
            }} />
        </div>
        <div className="gm-marks">
          {on && <Button variant="quiet" size="sm" onClick={() => playhead.seek(on.subject_s)}><i className="gm-m-onset" />Difference starts</Button>}
          {st && <Button variant="quiet" size="sm" onClick={() => playhead.seek(st.min_s)}><i className="gm-m-stick" />Slowest point</Button>}
        </div>
      </div>
      <div className="gm-controls">
        <div className="gm-play">
          <IconButton label="Back one frame" onClick={() => stepFrames(playhead, frames, -1)}><Glyph d="M8 5v14M19 5L11 12l8 7z" /></IconButton>
          <Button onClick={playhead.toggle} aria-label={playing ? "Pause" : "Play"}><Glyph d={playing ? "M7 5h3v14H7zM14 5h3v14h-3z" : "M7 4l13 8-13 8z"} />{playing ? "Pause" : "Play"}</Button>
          <IconButton label="Forward one frame" onClick={() => stepFrames(playhead, frames, 1)}><Glyph d="M16 5v14M5 5l8 7-8 7z" /></IconButton>
        </div>
        <Rates rate={rate} set={playhead.setRate} />
        <label className="gm-loop"><input type="checkbox" checked={loop} onChange={(e) => playhead.setLoop(e.target.checked)} />Loop</label>
      </div>
      <p className="gm-keys">Space plays. Arrow keys move one frame, with Shift ten.</p>
    </section>
  );
}

function Rates({ rate, set }: { rate: number; set: (r: number) => void }) {
  const name = useRef(`gm-rate-${Math.random().toString(36).slice(2)}`).current;
  return (
    <fieldset className="seg gm-rates"><legend className="visually-hidden">Playback speed</legend>
      {RATES.map((r) => <label key={r}><input type="radio" name={name} checked={r === rate} onChange={() => set(r)} aria-label={`${r} times speed`} /><span className="num">{r}×</span></label>)}
    </fieldset>
  );
}
const Glyph = ({ d }: { d: string }) => <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d={d} /></svg>;

function Lane({ who, label, parts }: { who: "now" | "then"; label: string; parts: { name: string; key: string; l: string; r: string }[]; pct: (x: number) => string }) {
  return (
    <div className={`gm-lane gm-lane-${who}`}>
      <span className="gm-lane-name">{label}</span>
      {parts.map((p) => <span key={p.key} className={`gm-phase gm-phase-${p.key}`} style={{ left: p.l, width: `calc(${p.r} - ${p.l})` }}><span>{p.name}</span></span>)}
    </div>
  );
}

const at = (a: RecordingAnalysis, k: "y" | "vy" | "sigma_pos" | "sigma_v", t: number) => lookup(a.motion.t, a.motion[k], t, a.motion.observed);
const hyp = (...x: (number | null)[]) => (x.some((v) => v == null) ? null : Math.hypot(...(x as number[])));

/** Scoreboard line: each rep's clock from the start of its drive, and the gap between them. */
function Readout({ cmp, sa, ra, sRep, rRep, t, rt, held }: {
  cmp: Comparison; sa: RecordingAnalysis; ra: RecordingAnalysis; sRep: GhostRep; rRep: GhostRep; t: number; rt: number; held: boolean;
}) {
  const units = useUnits();
  const s0 = sRep.concentric.start_s, r0 = rRep.concentric.start_s;
  const same = sa.motion.scale.unit === ra.motion.scale.unit && sa.motion.scale.unit !== "px", unit = sa.motion.scale.unit;
  const diff = (a: number | null, b: number | null) => (a == null || b == null ? null : a - b);
  const ys = at(sa, "y", t), yr = at(ra, "y", rt), hs = diff(ys, at(sa, "y", s0)), hr = diff(yr, at(ra, "y", r0));
  const rel = Math.hypot((hs ?? 0) * sa.motion.scale.sigma_rel, (hr ?? 0) * ra.motion.scale.sigma_rel);
  const gap: Measure = { value: same ? diff(hs, hr) : null, unit, sigma: hyp(at(sa, "sigma_pos", t), at(ra, "sigma_pos", rt), rel) };
  const dv: Measure = { value: same && !held ? diff(at(sa, "vy", t), at(ra, "vy", rt)) : null, unit: `${unit}/s`, sigma: hyp(at(sa, "sigma_v", t), at(ra, "sigma_v", rt)) };
  const show = (m: Measure) => {
    const f = units.measure(m);
    return f ? <><span className="num">{Number(f.value) === 0 ? f.value.replace("-", "") : (m.value ?? 0) > 0 ? `+${f.value}` : f.value.replace("-", "\u2212")}<small>{f.unit === "plate" ? "plates" : f.unit}</small></span>{f.sigma && <span className="gm-pm num">±{f.sigma}</span>}</> : <span className="num gm-none" title="Not measured here">–</span>;
  };
  return (
    <dl className="gm-readout">
      <div className="gm-r-now"><dt>Now</dt><dd><span className="num">{clock(t - s0)}<small>s</small></span></dd></div>
      <div className="gm-r-then"><dt>Then{held ? ", held" : ""}</dt><dd><span className="num">{clock(rt - r0)}<small>s</small></span></dd></div>
      <div><dt>Height gap</dt><dd>{show(gap)}</dd></div>
      <div><dt>Speed gap</dt><dd>{show(dv)}</dd></div>
    </dl>
  );
}
