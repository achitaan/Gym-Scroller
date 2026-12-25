import * as ort from "onnxruntime-web/wasm";
import runtimeUrl from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { DETECTOR_SIZE, bestPlate, detectorInput, MODEL_CACHE, MODEL_URL } from "./detector";
import { serve } from "./rpc";

export type DetectorRequest = { kind: "load" } | { kind: "detect"; frame: { data: ArrayBuffer; w: number; h: number } };

const MIN_BYTES = 1_000_000;     // an error page or the app's own index.html is far smaller than any model

let session: ort.InferenceSession | null = null;

async function modelBytes(): Promise<ArrayBuffer | null> {
  // The Cache API is missing on plain http, where the browser's ordinary cache has to do.
  const cache = "caches" in self ? await caches.open(MODEL_CACHE).catch(() => null) : null;
  const kept = await cache?.match(MODEL_URL);
  if (kept) return kept.arrayBuffer();
  const res = await fetch(MODEL_URL);
  if (!res.ok || res.headers.get("content-type")?.includes("text/html")) return null;
  const bytes = await res.arrayBuffer();
  if (bytes.byteLength < MIN_BYTES) return null;
  // A full disk only means downloading again next time.
  await cache?.put(MODEL_URL, new Response(bytes.slice(0), { headers: { "content-type": "application/octet-stream" } })).catch(() => undefined);
  return bytes;
}

async function load(): Promise<boolean> {
  const bytes = await modelBytes();
  if (!bytes) return false;
  ort.env.wasm.wasmPaths = { wasm: new URL(runtimeUrl, self.location.href).href };
  // With threads the bundled runtime starts this very file as its helper and waits for it forever.
  ort.env.wasm.numThreads = 1;
  try {
    session = await ort.InferenceSession.create(new Uint8Array(bytes), { executionProviders: ["wasm"] });
  } catch (err) {
    if ("caches" in self) await caches.delete(MODEL_CACHE);
    throw err;
  }
  return true;
}

serve<DetectorRequest & { id: number }>(async (m) => {
  if (m.kind === "load") return load();
  const { data, w, h } = m.frame;
  const input = new ort.Tensor("float32", detectorInput(new Uint8ClampedArray(data), w, h), [1, 3, DETECTOR_SIZE, DETECTOR_SIZE]);
  const out = await session!.run({ input });
  const labels = out.labels!;
  return bestPlate(out.dets!.data as Float32Array, labels.data as Float32Array, labels.dims[2]!, w, h);
});
