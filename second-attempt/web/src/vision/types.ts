import type { Calibration, Lift, TrackedSet } from "@/contracts";

/** A plate seed in SOURCE video pixels. */
export interface PlateSeed { x: number; y: number; radius: number; score: number; source: "tap" | "circle" | "detector" }

export interface TrackProgress {
  stage: "loading_models" | "tracking" | "finishing";
  /** 0..1 within the whole job */
  fraction: number;
  /** latest frame's overlay, source pixels; lets the UI draw while tracking */
  t?: number;
  bar?: { x: number; y: number; radius: number | null } | null;
  pose?: { x: number; y: number; score: number }[] | null;
}

export interface TrackOptions {
  video: HTMLVideoElement;          // loaded, same-origin blob URL
  lift: Lift;
  seed: PlateSeed;
  seedTime: number;                 // media time at which the seed is valid
  plateDiameterM: number;           // 0.45 for standard full-size plates
  range?: { start: number; end: number };
  targetFps?: number;               // default 30
  signal?: AbortSignal;
  onProgress?: (p: TrackProgress) => void;
}

export interface VisionApi {
  trackSet(opts: TrackOptions): Promise<TrackedSet>;
  /** Optional automatic plate finding at the current frame. Resolves null when nothing credible is found. */
  findPlate(video: HTMLVideoElement, signal?: AbortSignal): Promise<PlateSeed | null>;
  /** Snap a rough tap to the nearest circular plate edge; returns the tap with a default radius if no edge is found. */
  refineTap(video: HTMLVideoElement, x: number, y: number): PlateSeed;
  calibrate(radiusPx: number, plateDiameterM: number): Calibration;
}
