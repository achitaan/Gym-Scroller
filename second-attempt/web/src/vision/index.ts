import type { Calibration, TrackedFrame, TrackedSet } from "@/contracts";
import { type BarObservation, type Shift, steady } from "./bar";
import type { BarRequest } from "./bar.worker";
import { type Circle, findCircle } from "./circle";
import { MODEL_CACHE, MODEL_URL, type PlateBox } from "./detector";
import type { DetectorRequest } from "./detector.worker";
import { grayFromRgba } from "./image";
import { type GrabbedFrame, VideoFrames, abortable, keepAwake, throwIfAborted } from "./ingest";
import { POSE_MODEL, PoseEstimator, type PoseResult } from "./pose";
import type { PoseRequest } from "./pose.worker";
import { WorkerClient } from "./rpc";
import type { PlateSeed, TrackOptions, VisionApi } from "./types";

export type { PlateSeed, TrackOptions, TrackProgress, VisionApi } from "./types";

const DEFAULT_FPS = 30;
const POSE_FPS = 10;                  // joints move slower than the noise in single-frame landmarks; the bar needs the full rate
const POSE_TIMEOUT_MS = 20_000;       // far beyond the slowest phone: the model has stopped answering
const MAX_FRAMES = 7200;              // contract limit of TrackedSet.frames
const DEFAULT_RADIUS = 0.06;          // of frame height, when no rim is visible
const UNMEASURED_SCORE = 0.1;         // a tap with a guessed radius
const MIN_TAP_RIM = 0.45;             // the lifter has pointed at the plate, so a half-hidden rim is enough
const MIN_FOUND_RIM = 0.62;           // nobody has pointed at it, so most of the rim must be visible
const MIN_SCALE_SCORE = 0.4;          // below this the radius is a guess and must not become a scale
const EDGE_SIGMA_PX = 1.5;            // rim localisation after resampling, in source pixels
const FORESHORTENING_SIGMA = 0.03;    // about 14 degrees off side-on shortens the plate by 3 %, and we cannot see the angle
const MAX_REFINE_SHIFT = 0.15;        // in radii: a rim further than this from the detected box is some other circle
const MAX_REFINE_SCALE = 0.12;        // the box saw the whole plate; a circle of another size is a ring on it

/** What the first automatic plate search downloads, before compression: the detector and the runtime that runs it. */
export const PLATE_DETECTOR_BYTES = 38_392_438 + 14_848_852;

/** True when findPlate can run without the large first download. */
export async function plateDetectorReady(): Promise<boolean> {
  if (!("caches" in globalThis)) return false;
  const cache = await caches.open(MODEL_CACHE).catch(() => null);
  return Boolean(await cache?.match(MODEL_URL));
}

const WRISTS = [15, 16] as const;
const SHOULDERS = [11, 12] as const;
const HIPS = [23, 24] as const;

// Pixel centres sit at +0.5 in continuous source coordinates.
const toSource = (v: number, k: number) => (v + 0.5) * k;
const toWorking = (v: number, k: number) => v / k - 0.5;

function seedFrom(c: Circle, k: number, source: PlateSeed["source"]): PlateSeed {
  return { x: toSource(c.x, k), y: toSource(c.y, k), radius: c.radius * k, score: c.score, source };
}

const barClient = () => new WorkerClient(new Worker(new URL("./bar.worker.ts", import.meta.url), { type: "module" }));
const askBar = <T>(c: WorkerClient, m: BarRequest) => c.call<T>(m, [m.frame.data]);
const packed = (i: ImageData) => ({ data: i.data.slice().buffer as ArrayBuffer, w: i.width, h: i.height });

interface PoseSource { detect(image: ImageData, stepMs: number): Promise<PoseResult | null>; close(): void; where: string }

/** Worker first; browsers without WebGL in workers fall back to the main thread. Null when pose cannot run at all. */
async function openPose(): Promise<PoseSource | null> {
  const client = new WorkerClient(new Worker(new URL("./pose.worker.ts", import.meta.url), { type: "module" }));
  const ask = <T>(m: PoseRequest) => client.call<T>(m);
  try {
    const delegate = await ask<string>({ kind: "load" });
    return { detect: (image, stepMs) => ask({ kind: "detect", image, stepMs }), close: () => client.close(), where: `${delegate.toLowerCase()}-worker` };
  } catch {
    client.close();
  }
  try {
    const local = await PoseEstimator.load(false);
    return { detect: async (image, stepMs) => local.detect(image, stepMs), close: () => local.close(), where: `${local.delegate.toLowerCase()}-main` };
  } catch {
    return null;
  }
}

function calibrate(radiusPx: number, plateDiameterM: number): Calibration {
  if (!(radiusPx > 0) || !(plateDiameterM > 0)) return { method: "none", metres_per_pixel: null, sigma_rel: null, plate_diameter_m: null };
  return {
    method: "plate_diameter",
    metres_per_pixel: plateDiameterM / (2 * radiusPx),
    sigma_rel: Math.hypot(FORESHORTENING_SIGMA, EDGE_SIGMA_PX / radiusPx),
    plate_diameter_m: plateDiameterM,
  };
}

async function trackSet(opts: TrackOptions): Promise<TrackedSet> {
  const { video, seed, signal, onProgress } = opts;
  throwIfAborted(signal);
  video.pause();
  const returnTo = video.currentTime;
  const frames = new VideoFrames(video), k = frames.scale;
  const bar = barClient();
  const loading = openPose();
  let pose: PoseSource | null | undefined;      // undefined until loading is over
  const stop = () => {
    bar.close();
    if (!pose) return;
    pose.close();
    pose = null;
  };
  signal?.addEventListener("abort", stop);
  const letSleep = keepAwake();
  try {
    onProgress?.({ stage: "loading_models", fraction: 0 });
    const duration = await frames.duration(signal);
    const measuredFps = await frames.sourceFps(signal);
    pose = await abortable(loading, signal);

    const start = Math.max(0, opts.range?.start ?? 0), end = Math.min(duration, opts.range?.end ?? duration);
    const target = opts.targetFps ?? DEFAULT_FPS, sourceFps = measuredFps ?? target;
    let step = Math.max(1, Math.round(sourceFps / target)) / sourceFps;
    step = Math.max(step, (end - start) / (MAX_FRAMES - 2));
    const poseEvery = Math.max(1, Math.round(1 / (step * POSE_FPS)));
    const seedTime = Math.min(end, Math.max(start, opts.seedTime));
    const total = Math.max(1, Math.floor((end - start) / step));
    const out: TrackedFrame[] = [], shifts = new Map<TrackedFrame, Shift | null>();
    const where = pose?.where;
    let done = 0;

    const first = await frames.opening(seedTime, signal);
    // Aim at the middle of each frame's display interval so rounding never picks a neighbour.
    const aim = (n: number, dir: 1 | -1) => first.t + dir * n * step + 0.5 / sourceFps;
    const seedInFrame = { x: toWorking(seed.x, k), y: toWorking(seed.y, k), radius: seed.radius / k };

    // The bar must not wait for the slower pose model: poses fill their frames in when they are ready, one behind at most.
    let posing: Promise<void> = Promise.resolve(), freshPose: TrackedFrame["pose"] = null;
    const addPose = async (f: GrabbedFrame, frame: TrackedFrame, stepMs: number) => {
      if (!pose) return;
      let timer = 0;
      const late = new Promise<never>((_, reject) => { timer = window.setTimeout(() => reject(new Error("The pose model stopped.")), POSE_TIMEOUT_MS); });
      const r = await Promise.race([pose.detect(f.rgba, stepMs), late]).catch(() => {
        // The bar is what the speeds come from. Joints without a pose are reported as missing, which they are.
        pose?.close();
        pose = null;
        return null;
      }).finally(() => clearTimeout(timer));
      if (!r) return;
      frame.pose = freshPose = r.pose.map((p) => ({ ...p, x: p.x * k, y: p.y * k }));
      frame.world = r.world;
    };
    const record = (f: GrabbedFrame, b: BarObservation): TrackedFrame => {
      const seen = b.x !== null && b.y !== null;
      const frame: TrackedFrame = {
        t: f.t,
        bar: seen
          ? { x: toSource(b.x!, k), y: toSource(b.y!, k), radius: b.radius === null ? null : b.radius * k, score: b.score }
          : { x: null, y: null, radius: null, score: 0 },
        pose: null,
        world: null,
      };
      out.push(frame);
      shifts.set(frame, b.camera ?? null);
      done++;
      onProgress?.({
        stage: "tracking", fraction: Math.min(0.99, done / total), t: f.t,
        bar: seen ? { x: frame.bar.x!, y: frame.bar.y!, radius: frame.bar.radius ?? null } : null,
        pose: freshPose,
      });
      freshPose = null;
      return frame;
    };

    const walk = async (dir: 1 | -1) => {
      await askBar(bar, { kind: "seed", frame: packed(first.rgba), t: first.t, seed: seedInFrame });
      if (dir === 1) await addPose(first, record(first, { ...seedInFrame, score: 1, camera: { x: 0, y: 0 } }), 1000);
      const inRange = (n: number) => { const t = aim(n, dir); return dir === 1 ? t < end : t >= start && t > 0; };
      let last = first.t, n = 1;
      let next = inRange(n) ? frames.grab(aim(n, dir), step, signal) : null;
      while (next) {
        const f = await next;
        const index = n++;
        // Decode the next frame while the workers are busy with this one.
        next = inRange(n) ? frames.grab(aim(n, dir), step, signal) : null;
        next?.catch(() => undefined);
        if (!f || dir * (f.t - last) <= 1e-4) continue;
        last = f.t;
        const frame = record(f, await askBar<BarObservation>(bar, { kind: "track", frame: packed(f.rgba), t: f.t }));
        throwIfAborted(signal);
        if (index % poseEvery === 0) {
          await posing;
          // A one second gap tells the pose smoother that the backward pass does not continue the forward one.
          posing = addPose(f, frame, dir === -1 && index === poseEvery ? 1000 : poseEvery * step * 1000);
          posing.catch(() => undefined);
        }
      }
      await posing;
    };
    await walk(1);
    await walk(-1);

    onProgress?.({ stage: "finishing", fraction: 1 });
    out.sort((a, b) => a.t - b.t);
    const steadied = steady(out, shifts, k);
    const span = out.at(-1)!.t - out[0]!.t;
    const analysedFps = span > 0 ? (out.length - 1) / span : sourceFps;
    return {
      lift: opts.lift,
      video: { width: frames.width, height: frames.height, fps: measuredFps ?? analysedFps, duration_s: duration, analysed_fps: analysedFps },
      calibration: seed.score >= MIN_SCALE_SCORE
        ? calibrate(seed.radius, opts.plateDiameterM)
        : { method: "none", metres_per_pixel: null, sigma_rel: null, plate_diameter_m: null },
      frames: out,
      pose_model: where ? POSE_MODEL : null,
      bar_model: steadied ? "plate-lk-template/2, camera movement removed" : "plate-lk-template/2",
      runtime: where ? `browser: mediapipe/${where}, typescript/worker` : "browser: typescript/worker",
      recorded_at: null,
    };
  } catch (err) {
    throwIfAborted(signal);
    throw err;
  } finally {
    signal?.removeEventListener("abort", stop);
    stop();
    if (pose === undefined) void loading.then((p) => p?.close());
    letSleep();
    video.currentTime = returnTo;
  }
}

function refineTap(video: HTMLVideoElement, x: number, y: number): PlateSeed {
  const frames = new VideoFrames(video), k = frames.scale, img = frames.current();
  const px = toWorking(x, k), py = toWorking(y, k), reach = 0.12 * Math.max(img.width, img.height);
  const hit = findCircle(
    grayFromRgba(img.data, img.width, img.height),
    { x0: px - reach, y0: py - reach, x1: px + reach, y1: py + reach }, MIN_TAP_RIM, { x: px, y: py },
  );
  return hit ? seedFrom(hit, k, "tap") : { x, y, radius: DEFAULT_RADIUS * frames.height, score: UNMEASURED_SCORE, source: "tap" };
}

type Closer = (c: WorkerClient) => WorkerClient;

/** Undefined when the detector is not installed or cannot run here; null when it ran and saw no plate. */
async function detectPlate(img: ImageData, k: number, bar: WorkerClient, own: Closer): Promise<PlateSeed | null | undefined> {
  const client = own(new WorkerClient(new Worker(new URL("./detector.worker.ts", import.meta.url), { type: "module" })));
  const ask = <T>(m: DetectorRequest) => client.call<T>(m, m.kind === "detect" ? [m.frame.data] : []);
  let box: PlateBox | null;
  try {
    if (!(await ask<boolean>({ kind: "load" }))) return undefined;
    box = await ask<PlateBox | null>({ kind: "detect", frame: packed(img) });
  } catch {
    return undefined;
  }
  if (!box) return null;
  const rim = await askBar<Circle | null>(bar, { kind: "refine", frame: packed(img), circle: box });
  const agrees = rim !== null && rim.score >= MIN_TAP_RIM && Math.abs(rim.radius / box.radius - 1) < MAX_REFINE_SCALE
    && Math.hypot(rim.x - box.x, rim.y - box.y) < MAX_REFINE_SHIFT * box.radius;
  return seedFrom(agrees ? { ...rim, score: box.score } : box, k, "detector");
}

/** Looks for a plate rim at bar height, which the lifter's wrists give away in all three lifts. */
async function searchByWrists(img: ImageData, k: number, bar: WorkerClient, signal?: AbortSignal): Promise<PlateSeed | null> {
  const pose = await openPose();
  if (!pose) return null;
  try {
    throwIfAborted(signal);
    const body = (await pose.detect(img, 33))?.pose;
    throwIfAborted(signal);
    const wrists = WRISTS.map((i) => body?.[i]).filter((p) => p !== undefined && p.score > 0.5);
    if (!body || !wrists.length) return null;
    const mid = (pair: readonly [number, number]) => ({ x: (body[pair[0]]!.x + body[pair[1]]!.x) / 2, y: (body[pair[0]]!.y + body[pair[1]]!.y) / 2 });
    const s = mid(SHOULDERS), h = mid(HIPS), torso = Math.hypot(s.x - h.x, s.y - h.y);
    const xs = wrists.map((p) => p!.x), ys = wrists.map((p) => p!.y);
    const c = await askBar<Circle | null>(bar, {
      kind: "circle", frame: packed(img), minScore: MIN_FOUND_RIM,
      region: { x0: Math.min(...xs) - 1.2 * torso, x1: Math.max(...xs) + 1.2 * torso, y0: Math.min(...ys) - 0.5 * torso, y1: Math.max(...ys) + 0.5 * torso },
    });
    return c && seedFrom(c, k, "circle");
  } finally {
    pose.close();
  }
}

async function findPlate(video: HTMLVideoElement, signal?: AbortSignal): Promise<PlateSeed | null> {
  throwIfAborted(signal);
  const frames = new VideoFrames(video);
  const open: WorkerClient[] = [];
  const own: Closer = (c) => { open.push(c); return c; };
  const stop = () => open.forEach((c) => c.close());
  signal?.addEventListener("abort", stop);
  try {
    // A freshly loaded video can report data before it has painted anything, and would be read as a black picture.
    const img = (await frames.opening(video.currentTime, signal)).rgba;
    const bar = own(barClient());
    const detected = await detectPlate(img, frames.scale, bar, own);
    throwIfAborted(signal);
    const seed = detected === undefined ? await searchByWrists(img, frames.scale, bar, signal) : detected;
    throwIfAborted(signal);
    return seed;
  } catch (err) {
    throwIfAborted(signal);
    throw err;
  } finally {
    signal?.removeEventListener("abort", stop);
    stop();
  }
}

export const vision: VisionApi = { trackSet, findPlate, refineTap, calibrate };
export { calibrate, findPlate, refineTap, trackSet };
