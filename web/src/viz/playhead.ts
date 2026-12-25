import { useSyncExternalStore } from "react";

type Listener = (time: number) => void;

/**
 * One clock for the video, the trace, the 3D view and the path. It lives outside React state so
 * that 60 updates a second only touch the marks that move.
 */
export class Playhead {
  private listeners = new Set<Listener>();
  time: number;
  readonly start: number;
  readonly end: number;

  constructor(start: number, end: number, at = start) {
    this.start = start;
    this.end = end;
    this.time = Math.min(end, Math.max(start, at));
  }

  set(time: number): void {
    const next = Math.min(this.end, Math.max(this.start, time));
    if (next === this.time) return;
    this.time = next;
    for (const fn of this.listeners) fn(next);
  }

  subscribe = (fn: Listener): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };
}

/** Re-renders only when the selected value changes, so select something coarse. */
export function usePlayhead<T extends string | number | boolean | null>(head: Playhead, select: (time: number) => T): T {
  return useSyncExternalStore(head.subscribe, () => select(head.time));
}
