import type { Gray } from "@/vision/image";

function rng(seed: number) {
  return () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32);
}

function smoothNoise(seed: number, cell: number) {
  const r = rng(seed), n = 64, grid = Array.from({ length: n * n }, () => r());
  const at = (x: number, y: number) => grid[(((y % n) + n) % n) * n + (((x % n) + n) % n)]!;
  return (x: number, y: number) => {
    const X = x / cell, Y = y / cell, i = Math.floor(X), j = Math.floor(Y);
    const s = (f: number) => f * f * (3 - 2 * f), u = s(X - i), v = s(Y - j);
    return (at(i, j) * (1 - u) + at(i + 1, j) * u) * (1 - v) + (at(i, j + 1) * (1 - u) + at(i + 1, j + 1) * u) * v;
  };
}

const face = smoothNoise(5, 0.13);
const wall = smoothNoise(9, 11);

export interface Plate { x: number; y: number; r: number; spin?: number }
export interface Scene { w: number; h: number; plate: Plate | null; occluder?: { x0: number; x1: number }; noiseSeed?: number; gain?: number; plain?: boolean; wallShift?: { x: number; y: number }; flat?: boolean }

/** Analytic plate over a textured wall, 3x3 supersampled so sub-pixel motion is real. */
export function render({ w, h, plate, occluder, noiseSeed = 1, gain = 1, plain = false, wallShift = { x: 0, y: 0 }, flat = false }: Scene): Gray {
  const data = new Float32Array(w * h), noise = rng(noiseSeed * 7919);
  const c = Math.cos(plate?.spin ?? 0), s = Math.sin(plate?.spin ?? 0);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    let sum = 0;
    for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) {
      const X = x + i / 3, Y = y + j / 3;
      let v = flat ? 120 : 90 + 90 * wall(X - wallShift.x, Y - wallShift.y);
      if (plate) {
        const dx = (X - plate.x) / plate.r, dy = (Y - plate.y) / plate.r, d = Math.hypot(dx, dy);
        if (d < 1) {
          v = d < 0.12 ? 200 : 25 + (!plain && d > 0.45 && d < 0.8 ? 110 * face(c * dx + s * dy + 3, c * dy - s * dx + 3) : 10);
        }
      }
      if (occluder && X > occluder.x0 && X < occluder.x1) v = 60 + 70 * wall(X * 1.7 + 200, Y * 0.6);
      sum += v;
    }
    data[y * w + x] = Math.round(Math.min(255, (gain * sum) / 9 + (noise() + noise() - 1) * 6));
  }
  return { w, h, data };
}

/** Average of renders along the path the plate takes while the shutter is open. */
export function blurred(scene: Scene, dx: number, dy: number): Gray {
  const N = 5, out = new Float32Array(scene.w * scene.h);
  for (let k = 0; k < N; k++) {
    const f = k / (N - 1) - 0.5, p = scene.plate!;
    const g = render({ ...scene, plate: { ...p, x: p.x + f * dx, y: p.y + f * dy } });
    for (let i = 0; i < out.length; i++) out[i]! += g.data[i]! / N;
  }
  return { w: scene.w, h: scene.h, data: out };
}

export interface Bumper { x: number; y: number; r: number; paint: number; wall: number; farPlate?: boolean }

/** A bumper plate with every edge a real one has: bore, steel hub, printed ring, lettering, raised lip and rim. */
export function renderBumper(w: number, h: number, b: Bumper): Gray {
  const data = new Float32Array(w * h), noise = rng(77);
  const shade = (X: number, Y: number) => {
    const dx = (X - b.x) / b.r, dy = (Y - b.y) / b.r, d = Math.hypot(dx, dy), a = Math.atan2(dy, dx);
    if (d < 0.1) return 205;
    if (d < 0.42) return 110;
    if (d < 0.45) return 150;
    if (d < 0.7 && d > 0.5 && Math.abs(Math.sin(a)) > 0.8 && Math.sin(a * 26) > 0) return 225;
    if (Math.abs(d - 0.8) < 0.01) return b.paint * 0.6;
    if (d < 0.93) return b.paint;
    if (d < 1) return b.paint * 1.25;
    if (b.farPlate && Math.hypot(X - b.x - 0.16 * b.r, Y - b.y + 0.05 * b.r) < b.r) return b.paint * 0.4;
    if (Math.abs(X - b.x - 0.5 * b.r) < 0.35 * b.r && Y < b.y) return 165;
    return b.wall * (0.8 + 0.4 * wall(X, Y));
  };
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    let sum = 0;
    for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) sum += shade(x + i / 3, y + j / 3);
    data[y * w + x] = Math.round(Math.min(255, sum / 9 + (noise() + noise() - 1) * 5));
  }
  return { w, h, data };
}

/** The same picture as `scene`, seen by a camera that has moved: everything shifts by (dx, dy). */
export function shaken(scene: Scene, dx: number, dy: number): Gray {
  return render({ ...scene, plate: scene.plate && { ...scene.plate, x: scene.plate.x + dx, y: scene.plate.y + dy }, wallShift: { x: dx, y: dy } });
}
