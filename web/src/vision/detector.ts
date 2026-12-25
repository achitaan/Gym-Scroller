/** Pure input and output handling for the near-plate detector, kept apart from the runtime so it can be tested. */

export interface PlateBox { x: number; y: number; radius: number; score: number }

export const DETECTOR_SIZE = 576;
export const MODEL_URL = "/models/plate_576.int8.onnx";
export const MODEL_CACHE = "plate-detector-1";
const MEAN = [0.485, 0.456, 0.406] as const;
const STD = [0.229, 0.224, 0.225] as const;
const MIN_SCORE = 0.5;           // same as the server: only a confident detection may start a track
const MIN_ASPECT = 0.6;          // a plate seen from more than about 50 degrees off side-on is not measurable

/** The whole frame squashed to a square with bilinear sampling, as the model was exported for. */
export function detectorInput(rgba: Uint8ClampedArray, w: number, h: number): Float32Array {
  const n = DETECTOR_SIZE, out = new Float32Array(3 * n * n);
  for (let y = 0; y < n; y++) {
    const sy = Math.min(h - 1, Math.max(0, ((y + 0.5) * h) / n - 0.5)), y0 = Math.min(h - 2, sy | 0), fy = sy - y0;
    for (let x = 0; x < n; x++) {
      const sx = Math.min(w - 1, Math.max(0, ((x + 0.5) * w) / n - 0.5)), x0 = Math.min(w - 2, sx | 0), fx = sx - x0;
      const i = (y0 * w + x0) * 4;
      for (let c = 0; c < 3; c++) {
        const top = rgba[i + c]! * (1 - fx) + rgba[i + 4 + c]! * fx;
        const low = rgba[i + w * 4 + c]! * (1 - fx) + rgba[i + w * 4 + 4 + c]! * fx;
        out[(c * n + y) * n + x] = ((top * (1 - fy) + low * fy) / 255 - MEAN[c]!) / STD[c]!;
      }
    }
  }
  return out;
}

/** Most confident usable box in pixels of the frame, centre in pixel-centre coordinates. */
export function bestPlate(boxes: Float32Array, logits: Float32Array, classes: number, w: number, h: number): PlateBox | null {
  let best: PlateBox | null = null;
  for (let i = 0; i < logits.length / classes; i++) {
    const score = 1 / (1 + Math.exp(-logits[i * classes]!));
    if (score < MIN_SCORE || (best && score <= best.score)) continue;
    const bw = boxes[i * 4 + 2]! * w, bh = boxes[i * 4 + 3]! * h;
    if (Math.min(bw, bh) < MIN_ASPECT * Math.max(bw, bh)) continue;
    // Turning away from side-on only narrows the plate, so the longer side carries the diameter.
    best = { x: boxes[i * 4]! * w - 0.5, y: boxes[i * 4 + 1]! * h - 0.5, radius: Math.max(bw, bh) / 2, score };
  }
  return best;
}
