import { useSyncExternalStore } from "react";

/**
 * One clock for the whole screen: the SUBJECT recording's raw media time in seconds.
 * The stage drives it while playing; charts read it and call seek(). The reference time is always
 * derived through a TimeMap (see timemap.ts), never stored, so the two can not drift apart.
 */
export interface PlayheadState { t: number; playing: boolean; rate: number; start: number; end: number; loop: boolean }

export class Playhead {
  private state: PlayheadState;
  private listeners = new Set<() => void>();
  constructor(start: number, end: number) {
    this.state = { t: start, playing: false, rate: 1, start, end, loop: true };
  }
  get = () => this.state;
  subscribe = (l: () => void) => { this.listeners.add(l); return () => void this.listeners.delete(l); };
  private set(p: Partial<PlayheadState>) { this.state = { ...this.state, ...p }; this.listeners.forEach((l) => l()); }
  private clamp = (t: number) => Math.min(this.state.end, Math.max(this.state.start, t));
  /** User jump (chart click, scrub, step): pauses, lands on t. */
  seek = (t: number) => this.set({ t: this.clamp(t), playing: false });
  /** Stage only: progress while playing. */
  tick = (t: number) => { if (this.state.playing) this.set({ t: this.clamp(t) }); };
  play = () => this.set({ playing: true, t: this.state.t >= this.state.end - 1e-3 ? this.state.start : this.state.t });
  pause = () => this.set({ playing: false });
  toggle = () => (this.state.playing ? this.pause() : this.play());
  setRate = (rate: number) => this.set({ rate });
  setLoop = (loop: boolean) => this.set({ loop });
  setRange = (start: number, end: number) => this.set({ start, end, t: Math.min(end, Math.max(start, this.state.t)), playing: false });
}

export const usePlayhead = (p: Playhead) => useSyncExternalStore(p.subscribe, p.get, p.get);
