/** Deterministic frame access for a local video. Pixels stay in this tab. */

export interface GrabbedFrame { t: number; rgba: ImageData }

const WORKING_LONG_SIDE = 800;   // a 0.45 m plate filmed from 4 m is still about 60 px across
const PRESENT_TIMEOUT_MS = 250;  // a seek that lands on the frame already shown never presents a new one
const SEEK_TIMEOUT_MS = 8000;

/** The clip itself is the problem, and the message says what to do about it. */
export class ClipError extends Error {
  override readonly name = "ClipError";
}

export function throwIfAborted(signal?: AbortSignal) {
  if (signal?.aborted) throw signal.reason ?? new DOMException("Tracking was cancelled", "AbortError");
}

/** Lets a cancel through while something that cannot be cancelled itself, such as a model download, is still running. */
export function abortable<T>(work: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return work;
  return new Promise((resolve, reject) => {
    const stop = () => reject(signal.reason);
    if (signal.aborted) return stop();
    signal.addEventListener("abort", stop);
    void work.then(resolve, reject).finally(() => signal.removeEventListener("abort", stop));
  });
}

/** Resolves when the page is on screen. A locked phone or another tab stops video frames, so reading has to wait. */
function onScreen(signal?: AbortSignal): Promise<void> {
  let look = () => {};
  const shown = new Promise<void>((resolve) => {
    look = () => { if (!document.hidden) resolve(); };
    document.addEventListener("visibilitychange", look);
    look();
  });
  return abortable(shown, signal).finally(() => document.removeEventListener("visibilitychange", look));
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
    const bad = () => done(() => reject(new ClipError("Part of this clip cannot be read. The file may be damaged or only partly copied. Copy it again, or trim to the part that plays.")));
    const stop = () => done(() => reject(signal!.reason));
    const timer = setTimeout(() => done(() => reject(new ClipError("The clip stopped responding while it was being read. Close other apps and try again, or trim it to one set."))), timeoutMs);
    target.addEventListener(type, ok);
    target.addEventListener("error", bad);
    signal?.addEventListener("abort", stop);
  });
}

/** A frame that is already shown is not presented again until the video has moved away and back. */
const beside = (time: number) => (time > 0.5 ? time - 0.5 : time + 0.5);

/** Common capture rates; a measured interval is snapped only when it is within 2 % of one. */
const COMMON_FPS = [24, 25, 30, 50, 60, 120, 240];

export class VideoFrames {
  readonly width: number;
  readonly height: number;
  /** source pixels per working pixel */
  readonly scale: number;
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D;
  /** Whether the browser reports which frame it shows. Without that, a frame's time is the time that was asked for. */
  private timed: boolean;
  private lastPixels: Uint32Array | null = null;

  constructor(readonly video: HTMLVideoElement) {
    // videoWidth/Height and drawImage both already include the container's rotation.
    this.width = video.videoWidth;
    this.height = video.videoHeight;
    if (!this.width || !this.height) throw new ClipError("The clip has no picture yet. Wait for it to show, then try again.");
    const k = Math.min(1, WORKING_LONG_SIDE / Math.max(this.width, this.height));
    this.canvas = document.createElement("canvas");
    this.canvas.width = Math.round(this.width * k);
    this.canvas.height = Math.round(this.height * k);
    this.scale = this.width / this.canvas.width;
    this.ctx = this.canvas.getContext("2d", { willReadFrequently: true })!;
    this.ctx.imageSmoothingQuality = "high";
    this.timed = "requestVideoFrameCallback" in video;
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
    if (!this.timed) return null;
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

  /** The frame at `time`, even when it is already on screen. */
  async opening(time: number, signal?: AbortSignal): Promise<GrabbedFrame> {
    for (;;) {
      const shown = await this.grab(time, Infinity, signal);
      if (shown) return shown;
      await this.grab(beside(time), Infinity, signal);
      const again = await this.grab(time, Infinity, signal);
      if (again) return again;
      // The callback exists but stays silent for a paused video: go on without it.
      this.timed = false;
    }
  }

  /**
   * Seek, wait until the frame is really there, and return it with its own media timestamp.
   * Null when no frame starting within `maxAge` seconds before `time` was shown: the video held the previous one.
   */
  async grab(time: number, maxAge: number, signal?: AbortSignal): Promise<GrabbedFrame | null> {
    for (let dark = false; ;) {
      await onScreen(signal);
      // The screen went dark during the last attempt. Step away so that the frame is presented anew.
      const away = dark;
      dark = false;
      const note = () => { dark = true; };
      document.addEventListener("visibilitychange", note);
      try {
        if (away) await this.seek(beside(time), Infinity, signal);
        const frame = await this.seek(time, maxAge, signal);
        if (frame || !dark) return frame;
      } catch (err) {
        if (!dark || signal?.aborted || this.video.error) throw err;
      } finally {
        document.removeEventListener("visibilitychange", note);
      }
    }
  }

  private async seek(time: number, maxAge: number, signal?: AbortSignal): Promise<GrabbedFrame | null> {
    throwIfAborted(signal);
    const v = this.video, timed = this.timed;
    if (v.error) throw new ClipError("The browser stopped reading this clip. Choose it again.");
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
    const rgba = this.current();
    if (!timed) {
      // No two camera frames are identical, so equal pixels mean that the video held the previous one.
      const pixels = new Uint32Array(rgba.data.buffer), last = this.lastPixels;
      this.lastPixels = pixels;
      if (Number.isFinite(maxAge) && last?.every((p, i) => p === pixels[i])) return null;
    }
    return { t: mediaTime ?? v.currentTime, rgba };
  }

  /** The frame on screen now, without moving the video. */
  current(): ImageData {
    this.ctx.drawImage(this.video, 0, 0, this.canvas.width, this.canvas.height);
    return this.ctx.getImageData(0, 0, this.canvas.width, this.canvas.height);
  }
}

/** Asks the phone not to dim and lock during a long read. Returns the release; does nothing where that is not allowed. */
export function keepAwake(): () => void {
  let lock: WakeLockSentinel | null = null, over = false;
  const take = () => {
    if (over || document.hidden || !("wakeLock" in navigator)) return;
    navigator.wakeLock.request("screen").then((l) => { if (over) void l.release(); else lock = l; }, () => undefined);
  };
  take();
  // The browser drops the lock whenever the page leaves the screen.
  document.addEventListener("visibilitychange", take);
  return () => {
    over = true;
    document.removeEventListener("visibilitychange", take);
    void lock?.release();
  };
}
