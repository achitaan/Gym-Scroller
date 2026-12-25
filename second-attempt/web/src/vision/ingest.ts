/** Deterministic frame access for a local video. Pixels stay in this tab. */

export interface GrabbedFrame { t: number; rgba: ImageData }

const WORKING_LONG_SIDE = 800;   // a 0.45 m plate filmed from 4 m is still about 60 px across
const PRESENT_TIMEOUT_MS = 250;  // a seek that lands on the frame already shown never presents a new one
const SEEK_TIMEOUT_MS = 8000;

export function throwIfAborted(signal?: AbortSignal) {
  if (signal?.aborted) throw signal.reason ?? new DOMException("Tracking was cancelled", "AbortError");
}

function once(target: EventTarget, type: string, timeoutMs: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const done = (f: () => void) => {
      clearTimeout(timer);
      target.removeEventListener(type, ok);
      target.removeEventListener("error", bad);
      signal?.removeEventListener("abort", stop);
      f();
    };
    const ok = () => done(resolve);
    const bad = () => done(() => reject(new Error("This video could not be decoded by your browser.")));
    const stop = () => done(() => reject(signal!.reason));
    const timer = setTimeout(() => done(() => reject(new Error("The video stopped responding while it was being read."))), timeoutMs);
    target.addEventListener(type, ok);
    target.addEventListener("error", bad);
    signal?.addEventListener("abort", stop);
  });
}

/** Common capture rates; a measured interval is snapped only when it is within 2 % of one. */
const COMMON_FPS = [24, 25, 30, 50, 60, 120, 240];

export class VideoFrames {
  readonly width: number;
  readonly height: number;
  /** source pixels per working pixel */
  readonly scale: number;
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D;

  constructor(readonly video: HTMLVideoElement) {
    // videoWidth/Height and drawImage both already include the container's rotation.
    this.width = video.videoWidth;
    this.height = video.videoHeight;
    if (!this.width || !this.height) throw new Error("The video has no picture yet. Wait for it to load.");
    const k = Math.min(1, WORKING_LONG_SIDE / Math.max(this.width, this.height));
    this.canvas = document.createElement("canvas");
    this.canvas.width = Math.round(this.width * k);
    this.canvas.height = Math.round(this.height * k);
    this.scale = this.width / this.canvas.width;
    this.ctx = this.canvas.getContext("2d", { willReadFrequently: true })!;
    this.ctx.imageSmoothingQuality = "high";
  }

  /** Recorder output can report an infinite duration until the end has been visited. */
  async duration(signal?: AbortSignal): Promise<number> {
    const v = this.video;
    if (!Number.isFinite(v.duration)) {
      const known = once(v, "durationchange", SEEK_TIMEOUT_MS, signal);
      v.currentTime = Number.MAX_SAFE_INTEGER;
      await known;
    }
    return v.duration;
  }

  /** Measured from presented media timestamps during a short muted playback; null when the browser will not say. */
  async sourceFps(signal?: AbortSignal): Promise<number | null> {
    const v = this.video;
    if (!("requestVideoFrameCallback" in v)) return null;
    const { muted, playbackRate } = v;
    const at = v.currentTime;
    const times: number[] = [];
    v.muted = true;
    let handle = 0;
    try {
      await new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, 900);
        const tick = (_: number, m: VideoFrameCallbackMetadata) => {
          times.push(m.mediaTime);
          if (times.length >= 20) { clearTimeout(timer); resolve(); }
          else handle = v.requestVideoFrameCallback(tick);
        };
        handle = v.requestVideoFrameCallback(tick);
        // Slow playback keeps high frame rate clips from skipping frames on a 60 Hz screen.
        v.playbackRate = 0.25;
        v.play().catch(() => { clearTimeout(timer); resolve(); });
      });
    } finally {
      v.cancelVideoFrameCallback(handle);
      v.pause();
      v.playbackRate = playbackRate;
      v.muted = muted;
      v.currentTime = at;
    }
    throwIfAborted(signal);
    const gaps = times.slice(1).map((t, i) => t - times[i]!).filter((d) => d > 1e-4).sort((a, b) => a - b);
    if (gaps.length < 3) return null;
    // Mostly single frame steps at this speed, so the lower half is the frame interval and not a skipped frame.
    const low = gaps.slice(0, Math.ceil(gaps.length / 2));
    const fps = low.length / low.reduce((s, d) => s + d, 0);
    return COMMON_FPS.find((c) => Math.abs(fps / c - 1) < 0.02) ?? fps;
  }

  /**
   * Seek, wait until the frame is really there, and return it with its own media timestamp.
   * Null when no frame starting within `maxAge` seconds before `time` was shown: the video held the previous one.
   */
  async grab(time: number, maxAge: number, signal?: AbortSignal): Promise<GrabbedFrame | null> {
    throwIfAborted(signal);
    const v = this.video, timed = "requestVideoFrameCallback" in v;
    let mediaTime: number | null = null, handle = 0, arrived = () => {};
    const presented = new Promise<void>((resolve) => { arrived = resolve; });
    const listen = () => {
      handle = v.requestVideoFrameCallback((_, m) => {
        // A late report of the previous seek must not lend its timestamp to this frame.
        if (m.mediaTime > time + 1e-3 || m.mediaTime < time - maxAge) return listen();
        mediaTime = m.mediaTime;
        arrived();
      });
    };
    const seeked = once(v, "seeked", SEEK_TIMEOUT_MS, signal);
    if (timed) listen();
    v.currentTime = time;
    try {
      await seeked;
      if (timed) await Promise.race([presented, new Promise((r) => setTimeout(r, PRESENT_TIMEOUT_MS))]);
    } finally {
      if (timed) v.cancelVideoFrameCallback(handle);
    }
    if (timed && mediaTime === null) return null;
    this.ctx.drawImage(v, 0, 0, this.canvas.width, this.canvas.height);
    return { t: mediaTime ?? v.currentTime, rgba: this.ctx.getImageData(0, 0, this.canvas.width, this.canvas.height) };
  }

  /** The frame on screen now, without moving the video. */
  current(): ImageData {
    this.ctx.drawImage(this.video, 0, 0, this.canvas.width, this.canvas.height);
    return this.ctx.getImageData(0, 0, this.canvas.width, this.canvas.height);
  }
}
