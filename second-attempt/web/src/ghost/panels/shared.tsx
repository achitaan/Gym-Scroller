import { type KeyboardEvent, type PointerEvent, type RefObject, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Comparison, Curve } from "../contracts.gen";
import type { Playhead } from "../playhead";
import { axisToRaw, rawToAxis } from "./axis";
import type { Theme } from "./color";
import { clamp } from "./scale";

/** The inspected axis position, shared by every graph of a panel. Null = follow the video. */
export class Inspect {
  u: number | null = null;
  private ls = new Set<() => void>();
  set = (u: number | null) => { if (u !== this.u) { this.u = u; this.ls.forEach((l) => l()); } };
  subscribe = (l: () => void) => { this.ls.add(l); return () => void this.ls.delete(l); };
}
export const useInspect = () => useMemo(() => new Inspect(), []);

/** Runs `paint` on every playhead or hover change without a React render. */
export function usePaint(playhead: Playhead, inspect: Inspect | null, paint: () => void) {
  const f = useRef(paint);
  useLayoutEffect(() => { f.current = paint; paint(); });
  useEffect(() => {
    const run = () => f.current();
    const a = playhead.subscribe(run), b = inspect?.subscribe(run);
    return () => { a(); b?.(); };
  }, [playhead, inspect]);
}

export function useWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => setW(Math.floor(el.clientWidth));
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

const readTheme = (): Theme => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
export function useTheme(): Theme {
  const [t, setT] = useState<Theme>(readTheme);
  useEffect(() => {
    const mo = new MutationObserver(() => setT(readTheme()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => mo.disconnect();
  }, []);
  return t;
}

/**
 * Pointer and keyboard behaviour of every graph with the comparison axis along x:
 * hover inspects, press or drag seeks, arrows inspect, Enter or Space seeks.
 */
export function useAxisInput(c: Comparison, playhead: Playhead, inspect: Inspect, toU: (px: number) => number, onRow?: (py: number) => void, stepRow?: (d: number) => void) {
  const seek = (u: number) => { const t = axisToRaw(c, c.subject.t, u); if (t != null) playhead.seek(t); };
  const at = (e: PointerEvent<HTMLElement>) => {
    const b = e.currentTarget.getBoundingClientRect();
    onRow?.(e.clientY - b.top);
    return toU(e.clientX - b.left);
  };
  const g = c.grid, lo = g[0] ?? 0, hi = g[g.length - 1] ?? 1;
  const here = () => inspect.u ?? rawToAxis(c, c.subject.t, playhead.get().t) ?? lo;
  return {
    onPointerDown: (e: PointerEvent<HTMLElement>) => {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      const u = at(e);
      inspect.set(u);
      seek(u);
    },
    onPointerMove: (e: PointerEvent<HTMLElement>) => {
      const u = at(e);
      inspect.set(u);
      if (e.currentTarget.hasPointerCapture(e.pointerId)) seek(u);
    },
    onPointerUp: (e: PointerEvent<HTMLElement>) => { if (e.pointerType !== "mouse") inspect.set(null); },
    onPointerCancel: () => inspect.set(null),
    onPointerLeave: () => inspect.set(null),
    onBlur: () => inspect.set(null),
    onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
      const step = ((hi - lo) / Math.max(1, g.length - 1)) * (e.shiftKey ? 10 : 1);
      if (e.key === "ArrowRight") inspect.set(clamp(here() + step, lo, hi));
      else if (e.key === "ArrowLeft") inspect.set(clamp(here() - step, lo, hi));
      else if (e.key === "Home") inspect.set(lo);
      else if (e.key === "End") inspect.set(hi);
      else if (stepRow && (e.key === "ArrowUp" || e.key === "ArrowDown")) stepRow(e.key === "ArrowUp" ? -1 : 1);
      else if (e.key === "Enter" || e.key === " ") seek(here());
      else if (e.key === "Escape") inspect.set(null);
      else return;
      e.preventDefault();
      e.stopPropagation();
    },
  };
}

export const KEYS = "Arrow keys move the cursor, Enter jumps the video there.";
export const thenName = (c: Comparison) => (c.band ? `Median of ${c.band.n} reps` : c.references[0]?.label ?? "Reference");
export const thenShort = (c: Comparison) => (c.band ? "Usual" : "Then");

export function Key({ c, band }: { c: Comparison; band?: boolean }) {
  return (
    <p className="gm-p-key">
      <span><i className="gm-p-sw gm-p-sw-now" />Now<b>{c.subject.label}</b></span>
      <span><i className="gm-p-sw gm-p-sw-then" />{thenShort(c)}<b>{thenName(c)}{band && c.band ? ", 95 % interval shaded" : ""}</b></span>
    </p>
  );
}

export function UnitNote({ c }: { c: Comparison }) {
  if (c.unit === "m") return null;
  return <p className="gm-p-note">{c.unit === "plate" ? "Lengths are in plate diameters, not metres." : "Lengths are in pixels, not metres."} {c.unit_reason}</p>;
}

export const Hatch = ({ id }: { id: string }) => (
  <pattern id={id} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
    <line x1="0" y1="0" x2="0" y2="6" className="gm-p-hatch" />
  </pattern>
);

export type { Curve };
