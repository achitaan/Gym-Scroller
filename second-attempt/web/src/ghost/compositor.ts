import type { GhostFrame, GhostRep, RecordingAnalysis } from "./contracts.gen";
import {
  anchor, applySim, cameraOffset, commonWindow, compose, focusWindow, frameIndexAt, lookup, plateRadius, registration, sizeRatio, stable,
  type Pt, type Registration, type Sim,
} from "./geometry";

/** Colours on video are fixed: the picture under them does not change with the theme. */
export const ON_VIDEO = { now: "#f4f6f3", then: "#6ea8ff", slow: "#ff8a4c", fast: "#35c9b5", casing: "rgba(8,10,9,.72)" };

export type View = "overlay" | "side";
export interface Look {
  view: View; opacity: number; blend: "fade" | "difference"; paths: boolean; speed: boolean; skeleton: boolean;
  velocityColour: (v: number, lo: number, hi: number) => string;
}
export interface Actor { video: CanvasImageSource; analysis: RecordingAnalysis; rep: GhostRep; onset: number | null }
export interface Scene { s: Actor; r: Actor; reg: Registration; sizeFrom: "scale" | "plate" | "none"; speed: [number, number] }

export function makeScene(s: Actor, r: Actor, mirrored: boolean): Scene | null {
  const a = anchor(s.analysis, s.rep), b = anchor(r.analysis, r.rep);
  if (!a || !b) return null;
  const size = sizeRatio(s.analysis, r.analysis);
  const speeds = [s, r].flatMap(({ analysis: { motion: m }, rep }) =>
    m.t.flatMap((t, k) => (t >= rep.concentric.start_s && t <= rep.concentric.end_s ? [m.vy[k]!] : [])));
  return { s, r, reg: { k: size.k, mx: mirrored ? -1 : 1, a, b }, sizeFrom: size.from, speed: [Math.min(0, ...speeds), Math.max(0.01, ...speeds)] };
}

/** Canvas aspect (width / height) for a view; `want` is the shape of the room available. */
export function aspect(scene: Scene, view: View, want: number): number {
  const v = scene.s.analysis.track.video;
  if (view === "overlay") return v.width / focusWindow(scene.s.analysis, scene.s.rep, want).height;
  const w = commonWindow(scene.reg, v, scene.r.analysis.track.video);
  return (2 * (w.left + w.right)) / (w.up + w.down);
}

const OBSERVED = new Set(["detected", "tracked", "manual"]);

export function drawScene(c: CanvasRenderingContext2D, W: number, H: number, scene: Scene, iS: number, iR: number, look: Look) {
  const { s, r, reg } = scene;
  const vs = s.analysis.track.video, vr = r.analysis.track.video;
  const offS = cameraOffset(s.analysis.track, iS), offR = cameraOffset(r.analysis.track, iR);
  c.save();
  c.fillStyle = "#050606"; c.fillRect(0, 0, W, H);
  c.lineCap = "round"; c.lineJoin = "round";
  if (look.view === "overlay") {
    const k = W / vs.width, { top } = focusWindow(s.analysis, s.rep, W / H);
    const base: Sim = { k, mx: 1, tx: 0, ty: -top * k };
    const ghost = compose(base, registration(reg, offS, offR));
    image(c, s.video, base, vs);
    c.globalAlpha = look.blend === "difference" ? 1 : look.opacity;
    c.globalCompositeOperation = look.blend === "difference" ? "difference" : "source-over";
    if (look.blend === "difference" || look.opacity > 0) image(c, r.video, ghost, vr);
    c.globalAlpha = 1; c.globalCompositeOperation = "source-over";
    marks(c, r, iR, offR, ghost, "then", scene, look);
    marks(c, s, iS, offS, base, "now", scene, look);
  } else {
    const w = commonWindow(reg, vs, vr), k = H / (w.up + w.down), half = W / 2;
    // both panels are camera-stabilised on the anchor, at the same height and the same scale
    const S: Sim = { k, mx: 1, tx: k * (w.left - offS.x - reg.a.x), ty: k * (w.up - offS.y - reg.a.y) };
    const toS = registration(reg, { x: 0, y: 0 }, offR);
    const R: Sim = compose({ k, mx: 1, tx: half + k * (w.left - reg.a.x), ty: k * (w.up - reg.a.y) }, toS);
    for (const [x, actor, sim, i, off, who, v] of [[0, s, S, iS, offS, "now", vs], [half, r, R, iR, offR, "then", vr]] as const) {
      c.save(); c.beginPath(); c.rect(x, 0, half, H); c.clip();
      image(c, actor.video, sim, v);
      marks(c, actor, i, off, sim, who, scene, look);
      c.restore();
    }
    c.fillStyle = "#050606"; c.fillRect(half - 1, 0, 2, H);
  }
  c.restore();
}

function image(c: CanvasRenderingContext2D, img: CanvasImageSource, s: Sim, v: { width: number; height: number }) {
  c.save(); c.transform(s.mx * s.k, 0, 0, s.k, s.tx, s.ty); c.drawImage(img, 0, 0, v.width, v.height); c.restore();
}

function marks(c: CanvasRenderingContext2D, a: Actor, i: number, off: Pt, sim: Sim, who: "now" | "then", scene: Scene, look: Look) {
  const { track, motion } = a.analysis, colour = ON_VIDEO[who];
  const at = (f: GhostFrame): Pt | null => { const p = stable(track, f); return p && applySim(sim, { x: p.x + off.x, y: p.y + off.y }); };
  const here = track.frames[i];
  if (look.skeleton && here?.pose) skeleton(c, here.pose, sim, colour);
  if (look.paths) {
    const i0 = frameIndexAt(track.frames, a.rep.start_s), i1 = frameIndexAt(track.frames, a.rep.end_s);
    const pts = track.frames.slice(i0, i1 + 1).map((f) => ({ f, p: at(f), ok: OBSERVED.has(f.state ?? "lost") }));
    const line = (from: number, to: number, style: string | null, width: number, alpha = 1) => {
      c.lineWidth = width; c.globalAlpha = alpha;
      let open = false, dashed = false;
      const end = () => { if (open) c.stroke(); open = false; };
      for (let k = Math.max(1, from - i0); k <= to - i0 && k < pts.length; k++) {
        const p = pts[k - 1]!, q = pts[k]!;
        if (!p.p || !q.p || p.f.state === "lost" || q.f.state === "lost") { end(); continue; }
        const dash = !(p.ok && q.ok);
        if (!open || dash !== dashed || style === null) {
          end(); c.beginPath(); c.moveTo(p.p.x, p.p.y); c.setLineDash(dash ? [1, width * 2.2] : []);
          if (style !== null) c.strokeStyle = style;
          else {
            const v = lookup(motion.t, motion.vy, q.f.t);
            c.strokeStyle = v == null ? colour : look.velocityColour(v, scene.speed[0], scene.speed[1]);
          }
          open = true; dashed = dash;
        }
        c.lineTo(q.p.x, q.p.y);
      }
      end(); c.setLineDash([]); c.globalAlpha = 1;
    };
    const st = a.rep.sticking;
    if (st) line(frameIndexAt(track.frames, st.start_s) + 1, frameIndexAt(track.frames, st.end_s), ON_VIDEO.slow, 11, 0.42);
    line(i0, i1, colour, 1.5, 0.45);
    const now = Math.min(i, i1);
    line(i0, now, look.speed ? colour : ON_VIDEO.casing, look.speed ? 6.5 : 5.5);
    line(i0, now, look.speed ? null : colour, look.speed ? 3.5 : 3);
    if (a.onset != null) {
      const f = track.frames[frameIndexAt(track.frames, a.onset)], p = f && at(f);
      if (p) {
        c.beginPath(); c.moveTo(p.x, p.y - 8); c.lineTo(p.x + 8, p.y); c.lineTo(p.x, p.y + 8); c.lineTo(p.x - 8, p.y); c.closePath();
        c.fillStyle = "#050606"; c.fill(); c.lineWidth = 2.5; c.strokeStyle = colour; c.stroke();
      }
    }
  }
  if (here && here.x != null && here.y != null && here.state !== "lost") {
    const p = applySim(sim, { x: here.x, y: here.y }), rad = here.sy ?? plateRadius(track);
    if (rad) {
      for (const [w, col] of [[4.5, ON_VIDEO.casing], [2, colour]] as const) {
        c.beginPath(); c.ellipse(p.x, p.y, (here.sx ?? rad) * sim.k, rad * sim.k, 0, 0, 2 * Math.PI);
        c.setLineDash(OBSERVED.has(here.state ?? "lost") ? [] : [5, 6]); c.lineWidth = w; c.strokeStyle = col; c.stroke();
      }
      c.setLineDash([]);
    }
    c.beginPath(); c.arc(p.x, p.y, 4, 0, 2 * Math.PI); c.fillStyle = colour; c.fill(); c.lineWidth = 1.5; c.strokeStyle = ON_VIDEO.casing; c.stroke();
  }
}

const BONES: [number, number][] = [[11, 12], [23, 24], [11, 23], [12, 24], [11, 13], [13, 15], [12, 14], [14, 16], [23, 25], [25, 27], [24, 26], [26, 28], [27, 31], [28, 32]];
function skeleton(c: CanvasRenderingContext2D, pose: { x: number; y: number; score: number }[], sim: Sim, colour: string) {
  c.lineWidth = 2; c.strokeStyle = colour; c.globalAlpha = 0.8;
  for (const [a, b] of BONES) {
    const p = pose[a], q = pose[b];
    if (!p || !q || p.score < 0.5 || q.score < 0.5) continue;
    const u = applySim(sim, p), w = applySim(sim, q);
    c.beginPath(); c.moveTo(u.x, u.y); c.lineTo(w.x, w.y); c.stroke();
  }
  c.globalAlpha = 1;
}
