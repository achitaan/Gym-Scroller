import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import type { PlateSeed } from "@/vision/types";

/** Matches the tracker: below this the ring size is a guess and gives no scale. */
export const MIN_SCALE_SCORE = 0.4;
/** The lifter set the size by hand, so it counts as a measured rim and not as a guess. */
const HAND_SET_SCORE = 0.6;
const LOUPE = 128;

interface Props {
  video: HTMLVideoElement;
  width: number;
  height: number;
  seed: PlateSeed | null;
  /** The video has moved on from the frame the ring was placed on. */
  stale: boolean;
  onTap: (x: number, y: number) => void;
  onChange: (seed: PlateSeed) => void;
}

type Drag = { kind: "move"; dx: number; dy: number } | { kind: "size" };

export function PlateMarker({ video, width, height, seed, stale, onTap, onChange }: Props) {
  const svg = useRef<SVGSVGElement>(null);
  const loupe = useRef<HTMLCanvasElement>(null);
  const drag = useRef<Drag | null>(null);
  const [active, setActive] = useState(false);
  const [perPx, setPerPx] = useState(1);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setPerPx(width / (el.clientWidth || width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [width]);

  const live = seed && !stale;
  const point = (e: PointerEvent) => {
    const box = svg.current!.getBoundingClientRect();
    return { x: ((e.clientX - box.left) / box.width) * width, y: ((e.clientY - box.top) / box.height) * height };
  };
  const clamp = (v: number, hi: number) => Math.min(hi, Math.max(0, v));
  const edit = (next: Partial<PlateSeed>) => seed && onChange({ ...seed, ...next, source: "tap", score: Math.max(seed.score, HAND_SET_SCORE) });
  const move = (x: number, y: number) => seed && onChange({ ...seed, x: clamp(x, width), y: clamp(y, height) });

  useEffect(() => {
    const ctx = loupe.current?.getContext("2d");
    if (!active || !ctx || !seed) return;
    const reach = seed.radius * 1.3;
    ctx.fillStyle = "#0e100f";
    ctx.fillRect(0, 0, LOUPE * 2, LOUPE * 2);
    ctx.drawImage(video, seed.x - reach, seed.y - reach, reach * 2, reach * 2, 0, 0, LOUPE * 2, LOUPE * 2);
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(LOUPE, LOUPE, LOUPE / 1.3, 0, Math.PI * 2);
    ctx.moveTo(LOUPE - 12, LOUPE);
    ctx.lineTo(LOUPE + 12, LOUPE);
    ctx.moveTo(LOUPE, LOUPE - 12);
    ctx.lineTo(LOUPE, LOUPE + 12);
    ctx.stroke();
  }, [active, seed, video]);

  const down = (e: PointerEvent<SVGSVGElement>) => {
    const p = point(e);
    if (!live) {
      onTap(p.x, p.y);
      return;
    }
    const reach = 26 * perPx;
    const toHandle = Math.hypot(p.x - (seed.x + seed.radius * Math.SQRT1_2), p.y - (seed.y + seed.radius * Math.SQRT1_2));
    const toCentre = Math.hypot(p.x - seed.x, p.y - seed.y);
    if (toHandle < reach) drag.current = { kind: "size" };
    else if (toCentre < Math.max(reach, seed.radius)) drag.current = { kind: "move", dx: seed.x - p.x, dy: seed.y - p.y };
    else {
      onTap(p.x, p.y);
      return;
    }
    e.currentTarget.setPointerCapture(e.pointerId);
    setActive(true);
  };
  const drift = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    if (!d || !seed) return;
    const p = point(e);
    if (d.kind === "move") move(p.x + d.dx, p.y + d.dy);
    else edit({ radius: Math.max(6, Math.hypot(p.x - seed.x, p.y - seed.y)) });
  };
  const up = () => {
    // Dropped somewhere new without a known rim: look for one there. A ring sized by hand is left alone.
    if (drag.current?.kind === "move" && seed && seed.score < MIN_SCALE_SCORE) onTap(seed.x, seed.y);
    drag.current = null;
    setActive(false);
  };
  const key = (e: KeyboardEvent) => {
    if (!live) return;
    const n = e.shiftKey ? 10 : 1;
    const by = { ArrowLeft: [-n, 0], ArrowRight: [n, 0], ArrowUp: [0, -n], ArrowDown: [0, n] }[e.key];
    if (by) move(seed.x + by[0]!, seed.y + by[1]!);
    else if (e.key === "+" || e.key === "=") edit({ radius: seed.radius + n });
    else if (e.key === "-" || e.key === "_") edit({ radius: Math.max(6, seed.radius - n) });
    else return;
    e.preventDefault();
  };
  const h = seed ? seed.radius * Math.SQRT1_2 : 0;

  return (
    <>
      <svg ref={svg} viewBox={`0 0 ${width} ${height}`} onPointerDown={down} onPointerMove={drift} onPointerUp={up} onPointerCancel={up}>
        {seed && (
          <g
            className={`marker-focus${stale ? " marker-stale" : ""}`}
            role="application"
            tabIndex={stale ? -1 : 0}
            aria-label="Plate ring. Arrow keys move it, plus and minus resize it, Shift makes bigger steps."
            onKeyDown={key}
          >
            <circle className="marker-ring-edge" cx={seed.x} cy={seed.y} r={seed.radius} strokeWidth={5 * perPx} />
            <circle className="marker-ring" cx={seed.x} cy={seed.y} r={seed.radius} strokeWidth={2.5 * perPx} strokeDasharray={stale ? `${6 * perPx}` : undefined} />
            <path d={`M${seed.x - 8 * perPx} ${seed.y}h${16 * perPx}M${seed.x} ${seed.y - 8 * perPx}v${16 * perPx}`} stroke="#fff" strokeWidth={2 * perPx} />
            {!stale && <circle className="marker-handle" cx={seed.x + h} cy={seed.y + h} r={9 * perPx} strokeWidth={2 * perPx} />}
          </g>
        )}
      </svg>
      {active && seed && <canvas ref={loupe} className="loupe" width={LOUPE * 2} height={LOUPE * 2} style={{ [seed.x > width / 2 ? "left" : "right"]: 10 }} aria-hidden="true" />}
    </>
  );
}
