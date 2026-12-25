/** One hue, monotone lightness, the slow end carries the contrast in both themes. */
export type Theme = "light" | "dark";
type Rgb = readonly [number, number, number];
const RAMP: Record<Theme, readonly [Rgb, Rgb, Rgb]> = {
  light: [[92, 24, 4], [194, 65, 12], [240, 168, 124]],
  dark: [[255, 226, 204], [255, 138, 76], [142, 62, 22]],
};

/** Colour for a speed. vmin = slowest, vmax = fastest shown. */
export function bandColor(v: number, vmin: number, vmax: number, theme: Theme): string {
  const k = vmax > vmin ? Math.min(1, Math.max(0, (v - vmin) / (vmax - vmin))) : 0.5;
  const r = RAMP[theme], i = k < 0.5 ? 0 : 1, f = (k - i * 0.5) * 2, a = r[i]!, b = r[i + 1]!;
  const c = (j: 0 | 1 | 2) => Math.round(a[j] + f * (b[j] - a[j]));
  return `rgb(${c(0)} ${c(1)} ${c(2)})`;
}
