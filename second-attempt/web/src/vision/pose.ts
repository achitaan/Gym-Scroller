import { FilesetResolver, PoseLandmarker } from "@mediapipe/tasks-vision";
import type { Point2, Point3 } from "@/contracts";

export interface PoseResult { pose: Point2[]; world: Point3[] }

export const POSE_MODEL = "mediapipe/pose_landmarker_full/float16";
const MODEL_URL = "/models/pose_landmarker_full.task";
// The wasm loader is pulled in with a dynamic import, which the dev server only leaves alone for absolute URLs.
const wasmUrl = () => new URL("/wasm", self.location.origin).href;
const METRICS_HOST = "odml.pa.googleapis.com";
const unit = (v: number | undefined) => Math.min(1, Math.max(0, v ?? 0));

let metricsRefused = false;

/** MediaPipe Tasks posts usage metrics to Google and has no switch for it. Nothing leaves this app without consent, so refuse. */
function refuseMetrics() {
  if (metricsRefused) return;
  metricsRefused = true;
  const send = globalThis.fetch.bind(globalThis);
  globalThis.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, self.location.href);
    return url.hostname === METRICS_HOST ? Promise.reject(new TypeError("Metrics are turned off")) : send(input, init);
  };
}

/** Without a real GPU the browser emulates WebGL on the processor, which is far slower than the task's own CPU path. */
function hasGpu(): boolean {
  const canvas = typeof OffscreenCanvas === "undefined" ? document.createElement("canvas") : new OffscreenCanvas(1, 1);
  const gl = canvas.getContext("webgl2") as WebGL2RenderingContext | null;
  if (!gl) return false;
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  const name = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  return !/swiftshader|llvmpipe|software|basic render/i.test(name);
}

/** One person, landmarks in the pixels of the image given. Runs in a worker or on the main thread. */
export class PoseEstimator {
  private clock = 0;
  private constructor(private readonly task: PoseLandmarker, readonly delegate: "GPU" | "CPU") {}

  static async load(useModuleWasm: boolean): Promise<PoseEstimator> {
    refuseMetrics();
    const model = await fetch(MODEL_URL);
    if (!model.ok || model.headers.get("content-type")?.includes("text/html")) throw new Error("The pose model is not installed.");
    const bytes = new Uint8Array(await model.arrayBuffer());
    const files = await FilesetResolver.forVisionTasks(wasmUrl(), useModuleWasm);
    const create = (delegate: "GPU" | "CPU") =>
      PoseLandmarker.createFromOptions(files, {
        baseOptions: { modelAssetBuffer: bytes.slice(), delegate },
        runningMode: "VIDEO",
        numPoses: 1,
      });
    if (hasGpu()) {
      try {
        return new PoseEstimator(await create("GPU"), "GPU");
      } catch { /* the driver refused; the CPU path below always exists */ }
    }
    return new PoseEstimator(await create("CPU"), "CPU");
  }

  /** `stepMs` is the time since the previous call. The task needs a rising clock even when frames run backwards. */
  detect(image: ImageData, stepMs: number): PoseResult | null {
    this.clock += Math.max(1, Math.round(stepMs));
    const r = this.task.detectForVideo(image, this.clock);
    const lm = r.landmarks[0], w = r.worldLandmarks[0];
    if (!lm || !w || lm.length !== 33 || w.length !== 33) return null;
    return {
      pose: lm.map((p) => ({ x: p.x * image.width, y: p.y * image.height, score: unit(p.visibility) })),
      world: w.map((p) => ({ x: p.x, y: p.y, z: p.z, score: unit(p.visibility) })),
    };
  }

  close() { this.task.close(); }
}
