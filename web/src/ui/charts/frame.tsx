import { type PointerEvent, useEffect, useRef, useState } from "react";

/** Charts draw at real pixel size, so strokes and type never scale with the container. */
/** A chart that is told less than its real width would lose its right end, so `least` is what its place never goes below. */
export function useWidth<T extends HTMLElement>(initial = 340, least = 200) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => e && setWidth(Math.max(least, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

export const scale = (d0: number, d1: number, r0: number, r1: number) => (v: number) =>
  d1 === d0 ? (r0 + r1) / 2 : r0 + ((v - d0) / (d1 - d0)) * (r1 - r0);

/** Round tick values covering [lo, hi]. */
export function ticks(lo: number, hi: number, count: number): number[] {
  const raw = (hi - lo) / Math.max(1, count);
  if (!(raw > 0)) return [lo];
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(Number(v.toFixed(6)));
  return out;
}

export function nearest(xs: number[], x: number): number {
  let best = 0;
  for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i]! - x) < Math.abs(xs[best]! - x)) best = i;
  return best;
}

/** Pointer and arrow-key selection shared by every plot. */
export function useProbe(xs: number[]) {
  const [at, setAt] = useState<number | null>(null);
  const move = (e: PointerEvent<SVGSVGElement>) => {
    if (!xs.length) return;
    setAt(nearest(xs, e.clientX - e.currentTarget.getBoundingClientRect().left));
  };
  return {
    at: at != null && at < xs.length ? at : null,
    props: {
      tabIndex: 0,
      onPointerMove: move,
      onPointerDown: move,
      onPointerLeave: () => setAt(null),
      onBlur: () => setAt(null),
      onKeyDown: (e: React.KeyboardEvent) => {
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        const d = e.key === "ArrowRight" ? 1 : -1;
        setAt((a) => Math.min(xs.length - 1, Math.max(0, a == null ? xs.length - 1 : a + d)));
      },
    },
  };
}
