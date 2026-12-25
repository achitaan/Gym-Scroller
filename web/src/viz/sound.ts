import type { Rep, SetAnalysis } from "@/contracts";
import { indexAt, repSpan, sampleAt, topSpeed } from "./math";

/** A bar at rest sounds 220 Hz, the set's fastest moment two octaves higher. The way down has half that range and sits lower. */
const REST_HZ = 220;
const DOWN_REST_HZ = 196;
const UP_LEVEL = 0.3;
const DOWN_LEVEL = 0.08;
const TICK_LEVEL = 0.1;

export type Way = "up" | "down";
export interface Note { hz: number; level: number; way: Way }

/**
 * Speed as pitch. The ear hears ratios, so equal steps in speed are equal musical steps: half the top speed is one octave
 * below the top note. Nothing sounds higher than `top`, and a bar that stands still or slips back sounds the lowest note.
 */
export function pitchOf(speed: number, top: number, way: Way = "up"): number {
  const share = top > 0 ? Math.min(1, Math.max(0, speed / top)) : 0;
  return way === "up" ? REST_HZ * 4 ** share : DOWN_REST_HZ * 2 ** share;
}

/** The ear, and even more a phone's speaker, is weaker at low notes, so they get more level. Otherwise the tone would fade where it sinks. */
export function noteFor(speed: number, top: number, way: Way): Note {
  const hz = pitchOf(speed, top, way);
  return { hz, way, level: way === "up" ? UP_LEVEL * (REST_HZ / hz) ** 0.4 : DOWN_LEVEL };
}

/** What a set sounds like, worked out once. */
export interface Score { t: number[]; v: number[]; seen: boolean[]; reps: Rep[]; top: number; metric: boolean }

export function scoreOf(a: SetAnalysis): Score | null {
  const { t, v_mps, y_px, tracked } = a.trajectory;
  // Without a scale the speed in m/s is unknown, but which moment was faster is still true.
  const v = v_mps ?? y_px.map((_, i) => {
    const [from, to] = [Math.max(0, i - 1), Math.min(t.length - 1, i + 1)];
    return to > from ? (y_px[to]! - y_px[from]!) / (t[to]! - t[from]!) : 0;
  });
  const top = topSpeed({ ...a.trajectory, v_mps: v }, a.reps);
  return top == null ? null : { t, v, seen: tracked, reps: a.reps, top, metric: v_mps != null };
}

/** The note at a moment of the clip. Null, which is silence, between reps, at rest in the bottom, and where the bar was not seen. */
export function noteAt(s: Score, time: number): Note | null {
  if (!s.seen[indexAt(s.t, time)]) return null;
  const inside = (p: { start_s: number; end_s: number } | null | undefined) => !!p && time >= p.start_s && time <= p.end_s;
  const v = sampleAt(s.t, s.v, time);
  if (v == null) return null;
  if (s.reps.some((r) => inside(r.concentric))) return noteFor(v, s.top, "up");
  if (s.reps.some((r) => inside(r.eccentric))) return noteFor(-v, s.top, "down");
  return null;
}

export type Edge = "start" | "end";

/** Rep starts and ends that the clock passed on its way from one moment to the next. A jump passes none. */
export function edgesBetween(reps: readonly Rep[], from: number, to: number): Edge[] {
  if (to <= from || to - from > 0.5) return [];
  const passed = (at: number) => at > from && at <= to;
  return reps.flatMap((r) => {
    const { start, end } = repSpan(r);
    return [...(passed(start) ? ["start" as const] : []), ...(passed(end) ? ["end" as const] : [])];
  });
}

const FADE_S = 0.012;       // gain is never switched, only ramped, or the speaker would click
const GLIDE_S = 0.02;
/** Without a new note for this long the tone dies away by itself: a stalled video or a hidden tab must not leave it humming. */
export const HOLD_S = 0.25;
export const BLIP_S = 0.1;

interface Voice { tone: OscillatorNode; gain: GainNode }

/** One steady voice for the way up, a softer one for the way down, short ticks, and a limiter behind them all. */
export class BarSynth {
  private readonly voices: Record<Way, Voice>;
  private readonly mix: DynamicsCompressorNode;
  private readonly out: GainNode;

  constructor(private readonly ctx: BaseAudioContext) {
    this.out = new GainNode(ctx, { gain: 0.5 });
    this.mix = new DynamicsCompressorNode(ctx, { threshold: -10, knee: 0, ratio: 20, attack: 0.002, release: 0.1 });
    this.mix.connect(this.out).connect(ctx.destination);
    this.voices = { up: this.voice("triangle"), down: this.voice("sine") };
  }

  private voice(type: OscillatorType): Voice {
    const tone = new OscillatorNode(this.ctx, { type, frequency: REST_HZ });
    const gain = new GainNode(this.ctx, { gain: 0 });
    gain.gain.setValueAtTime(0, 0);
    tone.connect(gain).connect(this.mix);
    tone.start();
    return { tone, gain };
  }

  /** Sounds `note` from `at` on, or silence for null. Ends by itself after `hold` seconds unless another note follows. */
  play(note: Note | null, at = this.ctx.currentTime, hold = HOLD_S): void {
    for (const way of ["up", "down"] as const) {
      const { tone, gain } = this.voices[way];
      gain.gain.cancelScheduledValues(at);
      gain.gain.setTargetAtTime(note?.way === way ? note.level : 0, at, FADE_S);
      if (note?.way !== way) continue;
      tone.frequency.setTargetAtTime(note.hz, at, GLIDE_S);
      gain.gain.setTargetAtTime(0, at + hold, FADE_S);
    }
  }

  tick(edge: Edge, at = this.ctx.currentTime): void {
    const tone = new OscillatorNode(this.ctx, { type: "sine", frequency: edge === "start" ? 1320 : 990 });
    const gain = new GainNode(this.ctx, { gain: 0 });
    gain.gain.setValueAtTime(0, at);
    gain.gain.linearRampToValueAtTime(TICK_LEVEL, at + 0.004);
    gain.gain.setTargetAtTime(0, at + 0.004, 0.012);
    tone.connect(gain).connect(this.mix);
    tone.start(at);
    tone.stop(at + 0.12);
  }

  /** A velocity curve spread evenly over `seconds`. Missing values are silent. */
  curve(speeds: readonly (number | null)[], top: number, at: number, seconds: number): void {
    const step = seconds / Math.max(1, speeds.length - 1);
    speeds.forEach((v, i) => this.play(v == null ? null : noteFor(v, top, "up"), at + i * step, Math.max(HOLD_S, 2 * step)));
    this.play(null, at + seconds);
    this.tick("start", at);
    this.tick("end", at + seconds);
  }

  /** Fades everything. The nodes go when their context closes. */
  mute(): void {
    this.out.gain.setTargetAtTime(0, this.ctx.currentTime, FADE_S);
  }
}

/** A context may only start from a tap, so this is called in the handler. Rejects when the browser refuses. */
export async function openSpeaker(): Promise<Speaker> {
  const ctx = new AudioContext({ latencyHint: "interactive" });
  const speaker = new Speaker(ctx);
  await Promise.race([ctx.resume(), new Promise((done) => setTimeout(done, 1000))]);
  if (ctx.state === "running") return speaker;
  speaker.close();
  throw new Error("The browser did not start the sound.");
}

export class Speaker {
  readonly synth: BarSynth;
  constructor(readonly ctx: AudioContext) {
    this.synth = new BarSynth(ctx);
  }

  close(): void {
    this.synth.mute();
    setTimeout(() => void this.ctx.close().catch(() => {}), 100);
  }
}

/** While two reps are played against each other, the sound of the clip keeps quiet. */
export const stage = { solo: false };
