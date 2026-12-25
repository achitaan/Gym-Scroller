import type { GhostFrame, TimeMap } from "./contracts.gen";
import { frameIndexAt, seekTime } from "./geometry";
import type { Playhead } from "./playhead";
import { Seeker } from "./seeker";
import { mapTime } from "./timemap";

export interface Pair { iS: number; iR: number; held: boolean }
export type StageStatus = "loading" | "ready" | "error";

const MIN_RATE = 0.0625, MAX_RATE = 16; // what browsers accept for playbackRate

/** Seek one video and resolve once that frame can be drawn. */
export function seekVideo(v: HTMLVideoElement, t: number): Promise<void> {
  return new Promise((resolve, reject) => {
    const off = () => {
      v.removeEventListener("seeked", ok); v.removeEventListener("error", bad);
      v.removeEventListener("loadedmetadata", go); v.removeEventListener("loadeddata", ok);
    };
    const ok = () => { if (!v.seeking && v.readyState >= 2) { off(); resolve(); } };
    const bad = () => { off(); reject(v.error ?? new Error("video")); };
    const go = () => {
      const to = Math.min(t, Math.max(0, (v.duration || t) - 1e-3));
      if (Math.abs(v.currentTime - to) > 1e-4) v.currentTime = to;
      ok();
    };
    if (v.error) return void bad();
    v.addEventListener("seeked", ok); v.addEventListener("loadeddata", ok); v.addEventListener("error", bad);
    if (v.readyState >= 1) go(); else v.addEventListener("loadedmetadata", go);
  });
}

/** What the reference should do this instant. Pure, so it can be tested. */
export function followPlan(o: { target: number; shown: number; rate: number; slope: number; held: boolean; frame: number }):
  { do: "hold" } | { do: "step" } | { do: "reseek"; rate: number } | { do: "play"; rate: number } {
  if (o.held) return { do: "hold" };
  const want = o.rate * o.slope;
  if (want < MIN_RATE || want > MAX_RATE) return { do: "step" };
  const err = o.shown - o.target;
  if (Math.abs(err) > Math.max(0.1 * Math.max(1, want), 3 * o.frame)) return { do: "reseek", rate: want };
  if (Math.abs(err) <= o.frame) return { do: "play", rate: want };
  const nudged = want * (1 - Math.max(-0.5, Math.min(0.5, err / 0.15)));
  return { do: "play", rate: Math.min(MAX_RATE, Math.max(MIN_RATE, nudged)) };
}

/**
 * Drives two videos from one playhead. The subject is the clock; the reference follows through the time map.
 * Paused: both seek to an exact frame and nothing is drawn until both have it.
 */
export class StageEngine {
  private seeker: Seeker<Pair>;
  private running = 0; // token of the current run, 0 when stopped
  private token = 0;
  private lastT = NaN;
  private rTime = NaN; // media time of the reference frame on screen
  private sTime = NaN;
  private raf = 0;
  private since = 0; // when the current run began to play
  private alive = true;
  private unsub: () => void;
  pair: Pair | null = null;

  constructor(private s: HTMLVideoElement, private r: HTMLVideoElement, private fs: GhostFrame[], private fr: GhostFrame[],
    private map: TimeMap, private head: Playhead, private draw: (p: Pair) => void, private status: (s: StageStatus) => void) {
    this.seeker = new Seeker<Pair>(
      (p) => {
        const slow = setTimeout(() => this.alive && this.status("loading"), 250);
        return Promise.all([seekVideo(s, seekTime(fs, p.iS)), seekVideo(r, seekTime(fr, p.iR))]).finally(() => clearTimeout(slow));
      },
      (p) => { if (this.alive) { this.status("ready"); this.show(p); } },
      () => this.alive && this.status("error"),
    );
    this.watch(s, (t) => { this.sTime = t; if (this.running) this.step(t); });
    this.watch(r, (t) => { this.rTime = t; });
    this.unsub = head.subscribe(this.onHead);
    this.exact(head.get().t);
    if (head.get().playing) void this.start();
  }

  setMap(m: TimeMap) { this.map = m; if (!this.running) this.exact(this.head.get().t); }
  dispose() { this.alive = false; this.stop(); this.unsub(); this.seeker.cancel(); }

  private watch(v: HTMLVideoElement, f: (t: number) => void) {
    if (!("requestVideoFrameCallback" in v)) return;
    const loop: VideoFrameRequestCallback = (_n, meta) => { if (!this.alive) return; f(meta.mediaTime); v.requestVideoFrameCallback(loop); };
    v.requestVideoFrameCallback(loop);
  }

  private show(p: Pair) { this.pair = p; this.draw(p); }

  private at(t: number): Pair {
    const m = mapTime(this.map, t);
    return { iS: frameIndexAt(this.fs, t), iR: frameIndexAt(this.fr, m.t), held: m.held };
  }
  private exact(t: number) { this.lastT = t; this.seeker.request(this.at(t)); }

  private onHead = () => {
    const h = this.head.get();
    if (h.playing && !this.running) void this.start();
    else if (!h.playing && this.running) { this.stop(); this.exact(h.t); }
    else if (!h.playing && h.t !== this.lastT) this.exact(h.t);
    else if (this.running && this.s.playbackRate !== h.rate) this.s.playbackRate = h.rate;
  };

  private async start() {
    const me = (this.running = ++this.token);
    this.exact(this.head.get().t);
    await this.seeker.whenIdle();
    if (this.running !== me) return;
    const h = this.head.get();
    this.sTime = this.rTime = NaN;
    this.since = Infinity;
    this.s.playbackRate = h.rate;
    const m = mapTime(this.map, h.t), near = mapTime(this.map, h.t + 0.12), want = (h.rate * (near.t - m.t)) / 0.12;
    const both = !m.held && want >= MIN_RATE && want <= MAX_RATE;
    if (both) this.r.playbackRate = want;
    try { await Promise.all([this.s.play(), both ? this.r.play() : null]); } catch { if (this.running === me) this.head.pause(); return; }
    this.since = performance.now();
    let seen = -1;
    const tick = () => { // also covers browsers without requestVideoFrameCallback
      if (this.running !== me) return;
      const i = frameIndexAt(this.fs, this.s.currentTime);
      if (i !== seen && (!("requestVideoFrameCallback" in this.s) || Math.abs(this.s.currentTime - this.sTime) > 0.1 || this.s.ended)) {
        seen = i; this.step(this.s.currentTime);
      }
      this.raf = requestAnimationFrame(tick);
    };
    this.raf = requestAnimationFrame(tick);
  }

  private stop() { this.running = 0; cancelAnimationFrame(this.raf); this.s.pause(); this.r.pause(); }

  private step(t: number) {
    const h = this.head.get();
    if (t >= h.end - 1e-3 || this.s.ended) {
      this.stop();
      // tick() notifies onHead, which starts the next pass
      if (h.loop) this.head.tick(h.start); else this.head.seek(h.end);
      return;
    }
    if (t < h.start - 0.2) return;
    const held = this.follow(t, h.rate);
    if (held === "resync") { this.lastT = t; this.head.tick(t); this.stop(); void this.start(); return; }
    this.show({ iS: frameIndexAt(this.fs, t), iR: frameIndexAt(this.fr, this.refShown()), held });
    this.lastT = t;
    this.head.tick(t);
  }

  private refShown() { return Number.isNaN(this.rTime) || Math.abs(this.rTime - this.r.currentTime) > 0.1 ? this.r.currentTime : this.rTime; }

  private follow(t: number, rate: number): boolean | "resync" {
    const m = mapTime(this.map, t), h = 0.12, ahead = mapTime(this.map, t + h);
    const slope = ahead.held ? m.slope : (ahead.t - m.t) / h;
    const r = this.r, frame = 1 / 30;
    const plan = followPlan({ target: m.t, shown: this.refShown(), rate, slope, held: m.held, frame });
    const goTo = () => {
      const i = frameIndexAt(this.fr, m.t);
      if (!r.seeking && frameIndexAt(this.fr, r.currentTime) !== i) r.currentTime = seekTime(this.fr, i);
    };
    if (plan.do === "hold" || plan.do === "step") { if (!r.paused) r.pause(); goTo(); return m.held; }
    if (plan.do === "reseek") {
      // the ghost fell behind for good: line both up exactly, then carry on, rather than show a wrong pair
      if (this.running && performance.now() - this.since > 350) return "resync";
    }
    if (Math.abs(r.playbackRate - plan.rate) > 0.01) r.playbackRate = plan.rate;
    if (r.paused) r.play().catch(() => {});
    return false;
  }
}
