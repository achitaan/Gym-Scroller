import type { SetAnalysis } from "@/contracts";
import { indexAt, parseColor, type Rgb, rgb, speedMix } from "@/viz/math";
import { type Box, type Card, type Column, fitStrobe, type Ring } from "./card";

export type Shape = "story" | "post";
export const SIZE: Record<Shape, { w: number; h: number }> = { story: { w: 1080, h: 1920 }, post: { w: 1080, h: 1350 } };

/** Where each block sits. `foot` is the baseline of the last line. */
const LAYOUT = {
  story: { brand: 168, headTop: 250, headLines: 3, headSize: 134, labels: 1452, score: 1742, loadSize: 210, foot: 1846 },
  post: { brand: 104, headTop: 158, headLines: 2, headSize: 100, labels: 954, score: 1206, loadSize: 170, foot: 1296 },
} satisfies Record<Shape, unknown>;
const M = 72;

export interface Palette { bg: string; ink: string; ink2: string; ink3: string; rule: string; miss: string; makeFill: string; slow: Rgb; fast: Rgb }

/** The app's own tokens, read from a `.viz` element so that the image follows the theme in use. */
export function readPalette(el: Element): Palette {
  const css = getComputedStyle(el);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    bg: v("--bg"), ink: v("--ink"), ink2: v("--ink-2"), ink3: v("--ink-3"), rule: v("--rule-strong"), miss: v("--miss"), makeFill: v("--make-fill"),
    slow: parseColor(v("--viz-slow")), fast: parseColor(v("--viz-fast")),
  };
}

type Stretch = "extra-condensed" | "condensed" | "normal";
const font = (weight: number, stretch: Stretch, size: number) => `${weight} ${stretch} ${size}px "Archivo Variable"`;

/** Canvas text silently falls back to a system face unless the web font is already in memory. */
export async function loadFonts(): Promise<void> {
  const faces = await Promise.all(([[800, "extra-condensed"], [700, "condensed"], [500, "normal"]] as const).map(([w, s]) => document.fonts.load(font(w, s, 40), "Rep 4 0.15 \u00b1 %")));
  if (faces.some((f) => f.length === 0)) throw new Error("The app's font did not load.");
}

export function wrap(ctx: Pick<CanvasRenderingContext2D, "measureText">, text: string, width: number): string[] {
  const lines: string[] = [];
  for (const word of text.split(/\s+/)) {
    const joined = lines.length ? `${lines.at(-1)} ${word}` : word;
    if (lines.length && ctx.measureText(joined).width <= width) lines[lines.length - 1] = joined;
    else lines.push(word);
  }
  return lines;
}

/** Breaks a text into its fewest lines, then narrows them until they are about equally long. */
export function balance(ctx: Pick<CanvasRenderingContext2D, "measureText">, text: string, width: number): string[] {
  let best = wrap(ctx, text, width);
  for (let w = width - 20; w > width / 3; w -= 20) {
    const next = wrap(ctx, text, w);
    if (next.length > best.length || next.some((line) => ctx.measureText(line).width > w)) break;
    best = next;
  }
  return best;
}

/** Returns the y where the text ends. */
function headline(ctx: CanvasRenderingContext2D, text: string, y: number, largest: number, maxLines: number): number {
  const width = SIZE.story.w - 2 * M;
  let size = largest;
  ctx.font = font(800, "extra-condensed", size);
  while (wrap(ctx, text, width).length > maxLines && size > 48) ctx.font = font(800, "extra-condensed", (size -= 4));
  const lines = balance(ctx, text, width);
  lines.forEach((line, i) => ctx.fillText(line, M, y + size * (0.78 + i * 0.98)));
  return y + size * (0.98 * lines.length);
}

function light(ctx: CanvasRenderingContext2D, x: number, y: number, r: number, outcome: Card["reps"][number], p: Palette): void {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.lineWidth = Math.max(3, r * 0.2);
  if (outcome === "completed") {
    ctx.fillStyle = p.makeFill;
    ctx.fill();
    ctx.strokeStyle = p.ink;
    ctx.stroke();
    return;
  }
  const k = r * 0.42;
  ctx.strokeStyle = outcome === "failed" ? "#ffffff" : p.ink3;
  if (outcome === "failed") {
    ctx.fillStyle = "#c4161f";
    ctx.fill();
  } else ctx.stroke();
  ctx.lineCap = "round";
  ctx.beginPath();
  if (outcome === "failed") {
    ctx.moveTo(x - k, y - k);
    ctx.lineTo(x + k, y + k);
    ctx.moveTo(x + k, y - k);
    ctx.lineTo(x - k, y + k);
  } else {
    ctx.moveTo(x - k, y);
    ctx.lineTo(x + k, y);
  }
  ctx.stroke();
}

const color = (r: Ring, card: Card, slow: Rgb, fast: Rgb) => rgb(r.speed == null || !card.topSpeed ? fast : speedMix(r.speed, card.topSpeed, slow, fast));

/** Plates stacked in the order they happened. The last one is where the ascent ended, in the colour of its light. */
function plates(ctx: CanvasRenderingContext2D, column: Column, card: Card, at: (r: Ring) => [number, number], radius: number, p: Palette): void {
  column.rings.forEach((r, i) => {
    const last = i === column.rings.length - 1;
    const [x, y] = at(r);
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.globalAlpha = last ? 0.96 : 0.62;
    ctx.fillStyle = p.bg;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = last ? { completed: p.ink, failed: p.miss, uncertain: p.ink3 }[column.rep.outcome] : color(r, card, p.slow, p.fast);
    ctx.lineWidth = last ? 9 : 4;
    ctx.stroke();
    if (!last || radius < 40) return;
    ctx.beginPath();
    ctx.arc(x, y, radius * 0.34, 0, Math.PI * 2);
    ctx.lineWidth = 4;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(x, y, radius * 0.085, 0, Math.PI * 2);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.fill();
  });
}

function strobe(ctx: CanvasRenderingContext2D, card: Card, columns: Column[], box: Box, p: Palette): void {
  const all = columns.flatMap((c) => c.rings);
  if (all.length === 0) return;
  const heights = [0, card.lockout ?? 0, ...all.map((r) => r.y)];
  const [lo, hi] = [Math.min(...heights), Math.max(...heights)];
  const fit = fitStrobe(columns, card.plateRadius ?? (hi - lo) * 0.05, { lo, hi }, box);
  // Only a rep that did not get there needs the line it missed.
  const y = card.lockout == null || columns.at(-1)!.rep.outcome === "completed" ? null : fit.place(0, { x: 0, y: card.lockout, speed: null })[1];
  if (y != null) {
    ctx.strokeStyle = p.ink2;
    ctx.lineWidth = 2;
    ctx.setLineDash([12, 9]);
    ctx.beginPath();
    ctx.moveTo(box.x, y);
    ctx.lineTo(box.x + box.w, y);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  columns.forEach((c, i) => plates(ctx, c, card, (r) => fit.place(i, r), fit.ring, p));
  if (y != null) {
    ctx.font = font(700, "condensed", 34);
    const tw = ctx.measureText("lockout").width;
    ctx.fillStyle = p.bg;
    ctx.fillRect(box.x + box.w - tw - 12, y - 46, tw + 12, 42);
    ctx.textAlign = "right";
    ctx.fillStyle = p.ink2;
    ctx.fillText("lockout", box.x + box.w, y - 14);
    ctx.textAlign = "left";
  }
}

/** The moment itself, cropped around the bar, with the path that led to it. */
function still(ctx: CanvasRenderingContext2D, a: SetAnalysis, card: Card, { video, time }: Still, box: Box): void {
  const { width, height } = a.video;
  const traj = a.trajectory;
  const from = indexAt(traj.t, card.columns.at(-1)!.rep.concentric.start_s);
  const to = indexAt(traj.t, time);
  const [bx, by] = [traj.x_px[to]!, height - traj.y_px[to]!];
  const cover = Math.max(box.w / width, box.h / height);
  const [sw, sh] = [box.w / cover, box.h / cover];
  const sx = Math.min(width - sw, Math.max(0, bx - sw / 2));
  const sy = Math.min(height - sh, Math.max(0, by - sh / 2));
  const [kx, ky] = [video.videoWidth / width, video.videoHeight / height];
  ctx.save();
  ctx.beginPath();
  ctx.rect(box.x, box.y, box.w, box.h);
  ctx.clip();
  ctx.drawImage(video, sx * kx, sy * ky, sw * kx, sh * ky, box.x, box.y, box.w, box.h);
  const at = (i: number): [number, number] => [box.x + (traj.x_px[i]! - sx) * cover, box.y + (height - traj.y_px[i]! - sy) * cover];
  ctx.lineCap = "round";
  for (const edge of [true, false]) {
    ctx.lineWidth = edge ? 15 : 8;
    for (let i = from; i < to; i++) {
      if (!traj.tracked[i] || !traj.tracked[i + 1]) continue;
      ctx.strokeStyle = edge ? "rgb(0 0 0 / 0.55)" : color({ x: 0, y: 0, speed: traj.v_mps?.[i] ?? null }, card, [255, 58, 48], [255, 255, 255]);
      ctx.beginPath();
      ctx.moveTo(...at(i));
      ctx.lineTo(...at(i + 1));
      ctx.stroke();
    }
  }
  ctx.beginPath();
  ctx.arc(...at(to), 13, 0, Math.PI * 2);
  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "rgb(0 0 0 / 0.75)";
  ctx.lineWidth = 6;
  ctx.stroke();
  ctx.fill();
  ctx.restore();
}

/** A video element parked at `time`. */
export interface Still { video: HTMLVideoElement; time: number }
export interface CardImage { analysis: SetAnalysis; card: Card; shape: Shape; palette: Palette; still: Still | null }

export function drawCard(ctx: CanvasRenderingContext2D, { analysis, card, shape, palette: p, still: moment }: CardImage): void {
  const { w, h } = SIZE[shape];
  const l = LAYOUT[shape];
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";
  ctx.fillStyle = p.bg;
  ctx.fillRect(0, 0, w, h);

  // The wordmark, as in the app's header.
  for (const [x, r, fill] of [[M + 11, 11, p.miss], [M + 50, 19, p.ink]] as const) {
    ctx.beginPath();
    ctx.arc(x, l.brand - 13, r, 0, Math.PI * 2);
    ctx.fillStyle = fill;
    ctx.fill();
  }
  ctx.beginPath();
  ctx.arc(M + 89, l.brand - 13, 10, 0, Math.PI * 2);
  ctx.strokeStyle = p.rule;
  ctx.lineWidth = 5;
  ctx.stroke();
  ctx.fillStyle = p.ink;
  ctx.font = font(700, "condensed", 42);
  ctx.fillText("Second Attempt", M + 120, l.brand);
  if (card.synthetic) {
    ctx.font = font(700, "condensed", 34);
    const tw = ctx.measureText("Synthetic data").width;
    ctx.fillStyle = p.ink;
    ctx.fillRect(w - M - tw - 36, l.brand - 42, tw + 36, 58);
    ctx.fillStyle = p.bg;
    ctx.fillText("Synthetic data", w - M - tw - 18, l.brand - 1);
  }

  ctx.fillStyle = p.ink;
  const top = headline(ctx, card.headline, l.headTop, l.headSize, l.headLines) + 50;
  const box = { x: M, y: top, w: w - 2 * M, h: l.labels - 62 - top };
  const half = box.w / 2;
  const caption = (mid: number, title: string, below: string, outcome?: Card["reps"][number]) => {
    ctx.font = font(700, "condensed", 44);
    const tw = ctx.measureText(title).width;
    if (outcome) light(ctx, mid - tw / 2 - 12, l.labels - 14, 17, outcome, p);
    ctx.fillStyle = p.ink;
    ctx.fillText(title, mid - tw / 2 + (outcome ? 18 : 0), l.labels);
    ctx.font = font(500, "normal", 33);
    ctx.fillStyle = p.ink2;
    ctx.fillText(below, mid - ctx.measureText(below).width / 2, l.labels + 46);
  };
  const columns = moment ? card.columns.slice(-1) : card.columns;
  const field = moment ? { ...box, x: M + half + 20, w: half - 20 } : box;
  if (moment) {
    still(ctx, analysis, card, moment, { ...box, w: half - 20 });
    caption(M + (half - 20) / 2, columns[0]!.rep.outcome === "failed" ? "Where it stopped" : "Slowest point", `${moment.time.toFixed(1)} s into the clip`);
  }
  strobe(ctx, card, columns, field, p);
  columns.forEach((c, i) => caption(field.x + (field.w / columns.length) * (i + 0.5), c.name, c.speed, c.rep.outcome));

  ctx.fillStyle = p.rule;
  ctx.fillRect(M, l.score - l.loadSize * 0.72 - 34, w - 2 * M, 2);
  ctx.fillStyle = p.ink;
  const big = card.load ?? card.lift;
  let size = l.loadSize;
  do ctx.font = font(800, "extra-condensed", size);
  while (ctx.measureText(big).width > 600 && (size -= 6) > 60);
  ctx.fillText(big, M - 4, l.score);
  ctx.textAlign = "right";
  ctx.font = font(700, "condensed", 50);
  ctx.fillText(`${card.load ? `${card.lift}, ` : ""}${card.reps.length} ${card.reps.length === 1 ? "rep" : "reps"}`, w - M, l.score - l.loadSize * 0.72 + 40);
  ctx.textAlign = "left";
  const perRow = 6;
  const r = card.reps.length > perRow ? 17 : 22;
  card.reps.forEach((o, i) => {
    const row = Math.floor(i / perRow);
    const inRow = Math.min(perRow, card.reps.length - row * perRow);
    light(ctx, w - M - r - 2 - (inRow - 1 - (i % perRow)) * r * 2.6, l.score - r - 2 - (Math.ceil(card.reps.length / perRow) - 1 - row) * r * 2.6, r, o, p);
  });

  ctx.font = font(500, "normal", 28);
  ctx.fillStyle = p.ink2;
  const every = `${card.plateRadius == null ? "One ring" : "One plate outline"} every ${card.step} s: the closer they sit, the slower the bar.`;
  ctx.fillText(every, M, l.foot);
  ctx.fillText(card.notes.join(" "), M, l.foot + 36);
}
