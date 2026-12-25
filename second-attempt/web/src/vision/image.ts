/** Grayscale image maths shared by the tracker and the circle finder. No DOM, so it runs in workers and in node. */

export interface Gray { w: number; h: number; data: Float32Array }

export function grayFromRgba(rgba: Uint8ClampedArray | Uint8Array, w: number, h: number): Gray {
  const data = new Float32Array(w * h);
  for (let i = 0, j = 0; i < data.length; i++, j += 4) {
    data[i] = 0.299 * rgba[j]! + 0.587 * rgba[j + 1]! + 0.114 * rgba[j + 2]!;
  }
  return { w, h, data };
}

/** Bilinear sample with edge clamping. Integer coordinates are pixel centres. */
export function sample(g: Gray, x: number, y: number): number {
  const { w, h, data } = g;
  const cx = x < 0 ? 0 : x > w - 1.001 ? w - 1.001 : x;
  const cy = y < 0 ? 0 : y > h - 1.001 ? h - 1.001 : y;
  const x0 = cx | 0, y0 = cy | 0;
  const fx = cx - x0, fy = cy - y0, i = y0 * w + x0;
  const a = data[i]!, b = data[i + 1]!, c = data[i + w]!, d = data[i + w + 1]!;
  return a + (b - a) * fx + (c - a + (a - b - c + d) * fx) * fy;
}

/** Blur with [1 4 6 4 1]/16 and keep even pixels, so x_half = x / 2 exactly. */
function halve(g: Gray): Gray {
  const { w, h, data } = g;
  const nw = (w + 1) >> 1, nh = (h + 1) >> 1;
  const rows = new Float32Array(nw * h);
  for (let y = 0; y < h; y++) {
    const o = y * w;
    for (let x = 0; x < nw; x++) {
      const c = x * 2;
      const l1 = c > 0 ? c - 1 : 0, l2 = c > 1 ? c - 2 : 0;
      const r1 = c + 1 < w ? c + 1 : w - 1, r2 = c + 2 < w ? c + 2 : w - 1;
      rows[y * nw + x] =
        (data[o + l2]! + data[o + r2]! + 4 * (data[o + l1]! + data[o + r1]!) + 6 * data[o + c]!) / 16;
    }
  }
  const out = new Float32Array(nw * nh);
  for (let y = 0; y < nh; y++) {
    const c = y * 2;
    const u1 = (c > 0 ? c - 1 : 0) * nw, u2 = (c > 1 ? c - 2 : 0) * nw;
    const d1 = (c + 1 < h ? c + 1 : h - 1) * nw, d2 = (c + 2 < h ? c + 2 : h - 1) * nw;
    for (let x = 0; x < nw; x++) {
      out[y * nw + x] =
        (rows[u2 + x]! + rows[d2 + x]! + 4 * (rows[u1 + x]! + rows[d1 + x]!) + 6 * rows[c * nw + x]!) / 16;
    }
  }
  return { w: nw, h: nh, data: out };
}

/** Level i is the image scaled by 2^-i. */
export function pyramid(g: Gray, levels: number): Gray[] {
  const out = [g];
  while (out.length < levels) {
    const last = out[out.length - 1]!;
    if (Math.min(last.w, last.h) < 32) break;
    out.push(halve(last));
  }
  return out;
}
