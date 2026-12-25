import { useEffect, useMemo, useRef } from "react";
import type { SetAnalysis } from "@/contracts";
import { indexAt, type Rgb, repAt, rgb, sampleAt, speedMix, stickingTime, topSpeed } from "@/viz/math";
import type { Playhead } from "@/viz/playhead";

const FAST: Rgb = [255, 255, 255];
const SLOW: Rgb = [255, 58, 48];

interface Props { analysis: SetAnalysis; head: Playhead; sources: { src: string; type?: string }[]; onReady: (v: HTMLVideoElement | null) => void; onError: () => void }

/** The lifter's own clip with the tracked bar drawn on top of it, frame by frame. */
export function VideoStage({ analysis, head, sources, onReady, onError }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const { trajectory: traj, reps, video: meta } = analysis;
  const top = useMemo(() => topSpeed(traj, reps), [traj, reps]);
  const sticks = useMemo(() => new Map(reps.map((r) => [r.index, stickingTime(traj, r)])), [traj, reps]);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (!el || !ctx) return;
    let raf = 0;
    const draw = () => {
      raf = 0;
      const time = head.time;
      const w = el.clientWidth;
      const h = el.clientHeight;
      const dpr = Math.min(2, devicePixelRatio);
      if (el.width !== Math.round(w * dpr) || el.height !== Math.round(h * dpr)) {
        el.width = Math.round(w * dpr);
        el.height = Math.round(h * dpr);
      }
      const fit = Math.min(w / meta.width, h / meta.height);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.translate((w - meta.width * fit) / 2, (h - meta.height * fit) / 2);
      ctx.lineCap = "round";
      const at = (i: number): [number, number] => [traj.x_px[i]! * fit, (meta.height - traj.y_px[i]!) * fit];
      const rep = repAt(reps, time) ?? [...reps].reverse().find((r) => r.concentric.end_s <= time);
      const i1 = indexAt(traj.t, time);
      if (rep) {
        const i0 = indexAt(traj.t, rep.concentric.start_s);
        const stop = Math.min(i1, indexAt(traj.t, rep.concentric.end_s));
        for (const pass of ["edge", "line"] as const) {
          ctx.lineWidth = pass === "edge" ? 7 : 4;
          for (let i = i0; i < stop; i++) {
            if (!traj.tracked[i] || !traj.tracked[i + 1]) continue;
            ctx.strokeStyle = pass === "edge" ? "rgb(0 0 0 / 0.55)" : rgb(top && traj.v_mps ? speedMix(traj.v_mps[i]!, top, SLOW, FAST) : FAST);
            ctx.beginPath();
            ctx.moveTo(...at(i));
            ctx.lineTo(...at(i + 1));
            ctx.stroke();
          }
        }
        const stick = sticks.get(rep.index);
        if (stick != null && stick <= time + 1e-3) {
          const [sx, sy] = at(indexAt(traj.t, stick));
          ctx.fillStyle = rgb(SLOW);
          ctx.strokeStyle = "rgb(0 0 0 / 0.55)";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(sx + 10, sy);
          ctx.lineTo(sx + 21, sy - 7);
          ctx.lineTo(sx + 21, sy + 7);
          ctx.closePath();
          ctx.stroke();
          ctx.fill();
        }
      }
      if (traj.tracked[i1]) {
        const x = sampleAt(traj.t, traj.x_px, time)! * fit;
        const y = (meta.height - sampleAt(traj.t, traj.y_px, time)!) * fit;
        ctx.beginPath();
        ctx.arc(x, y, 7, 0, Math.PI * 2);
        ctx.fillStyle = "#fff";
        ctx.strokeStyle = "rgb(0 0 0 / 0.75)";
        ctx.lineWidth = 3;
        ctx.stroke();
        ctx.fill();
      }
    };
    const queue = () => { raf ||= requestAnimationFrame(draw); };
    queue();
    const off = head.subscribe(queue);
    const ro = new ResizeObserver(queue);
    ro.observe(el);
    return () => {
      off();
      ro.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [traj, reps, meta, top, sticks, head]);

  return (
    <div className="clip" style={{ aspectRatio: `${meta.width} / ${meta.height}` }}>
      <video ref={onReady} muted playsInline preload="auto" aria-label="The clip this analysis was read from">
        {sources.map((s, i) => <source key={s.src} src={s.src} type={s.type} onError={i === sources.length - 1 ? onError : undefined} />)}
      </video>
      <canvas ref={canvas} aria-hidden="true" />
    </div>
  );
}
