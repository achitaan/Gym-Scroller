/** Units and plain language. Differences are described, never explained. Pure. */
import type { Measure as HostMeasure, UnitSystem } from "@/contracts";
import { formatMeasure } from "@/ui/units";
import type { ChannelName, Comparison, DivergenceEvent, Measure } from "../contracts.gen";

type Unit = Comparison["unit"];
export const MINUS = "\u2212";
export const NOISE_Z = 2;
export type Quantity = "length" | "speed" | "accel" | "time";

export interface Shown { k: number; unit: string; digits: number }
export function shownUnit(unit: Unit, q: Quantity, system: UnitSystem): Shown {
  if (q === "time") return { k: 1, unit: "s", digits: 2 };
  if (q === "length") return unit === "m"
    ? system === "imperial" ? { k: 39.3701, unit: "in", digits: 1 } : { k: 100, unit: "cm", digits: 1 }
    : unit === "plate" ? { k: 1, unit: "plates", digits: 2 } : { k: 1, unit: "px", digits: 0 };
  const base = unit === "m" ? "m" : unit === "plate" ? "plates" : "px";
  return { k: 1, unit: q === "speed" ? `${base}/s` : `${base}/s\u00b2`, digits: unit === "px" ? 0 : q === "speed" ? 2 : 1 };
}

export const num = (v: number, digits: number, signed = false) => {
  const s = Math.abs(v).toFixed(digits), zero = Number(s) === 0;
  return (v < 0 && !zero ? MINUS : signed && !zero ? "+" : "") + s;
};

/** Host formatting where the host knows the unit; plates, pixels and accelerations here. */
export function showMeasure(m: Measure, system: UnitSystem): { value: string; sigma: string | null; unit: string } | null {
  if (!Number.isFinite(m.value ?? NaN)) return null;
  const v = m.value!, own = /^(plate|px)/.test(m.unit) || m.unit.includes("/s") || m.unit === "% ROM";
  if (!own) {
    const f = formatMeasure(m as HostMeasure, system);
    return f && { ...f, value: num(v, 0) === "0" && Number(f.value) === 0 ? f.value.replace("-", "") : f.value.replace("-", MINUS) };
  }
  const digits = /^px/.test(m.unit) || m.unit === "% ROM" ? 0 : /s(2|\u00b2|\^2)$/.test(m.unit) ? 1 : 2;
  const unit = m.unit.replace(/^plates?/, "plates").replace(/\^?2$/, "\u00b2");
  return { value: num(v, digits), sigma: isFinite(m.sigma ?? NaN) ? num(Math.abs(m.sigma!), digits) : null, unit: unit === "% ROM" ? "% of height" : unit };
}

export const CHANNEL: Record<ChannelName, { label: string; q: Quantity; more: string; less: string; slowWhen: 1 | -1 }> = {
  vertical: { label: "Height", q: "length", more: "higher", less: "lower", slowWhen: -1 },
  horizontal: { label: "Horizontal", q: "length", more: "further right", less: "further left", slowWhen: -1 },
  elapsed: { label: "Time", q: "time", more: "later", less: "earlier", slowWhen: 1 },
  velocity: { label: "Bar speed", q: "speed", more: "faster", less: "slower", slowWhen: -1 },
  acceleration: { label: "Acceleration", q: "accel", more: "more acceleration", less: "less acceleration", slowWhen: -1 },
};

/** "0.12 m/s slower" */
export function deltaWords(ch: ChannelName, delta: number, unit: Unit, system: UnitSystem): string {
  const c = CHANNEL[ch], u = shownUnit(unit, c.q, system), s = num(Math.abs(delta) * u.k, u.digits);
  return Number(s) === 0 ? "no visible difference" : `${s}\u00a0${u.unit} ${delta > 0 ? c.more : c.less}`;
}

/** z also contains a practical floor, so a gap can be measurable and still too small to flag. */
export function noiseWords(z: number, delta = 0, sigma = Infinity): string {
  const a = Math.abs(z);
  if (a < NOISE_Z) return Math.abs(delta) > NOISE_Z * sigma ? "too small to flag" : "within measurement noise";
  return a >= 20 ? "more than 20x the measurement noise" : `about ${a < 3 ? a.toFixed(1).replace(".0", "") : Math.round(a)}x the measurement noise`;
}

/** Colour bin of a signed z: 0 is noise, sign follows "slower / behind" (-) or "faster / ahead" (+). */
export function zBin(z: number | null | undefined, slowWhen: 1 | -1): number | null {
  if (z == null || !Number.isFinite(z)) return null;
  const a = Math.abs(z), b = a < NOISE_Z ? 0 : a < 3 ? 1 : a < 5 ? 2 : 3;
  return b === 0 ? 0 : b * (Math.sign(z) === slowWhen ? -1 : 1);
}

export const exceeds = (m: Measure): boolean | null =>
  m.value == null || m.sigma == null ? null : Math.abs(m.value) > NOISE_Z * m.sigma;

export function axisWords(c: Pick<Comparison, "axis">, u: number): string {
  if (c.axis === "height") return `${Math.round(u * 100)} % of the lift height`;
  if (c.axis === "phase") {
    const p = Math.min(2, Math.max(0, Math.floor(u)));
    return `${Math.round((u - p) * 100)} % through the ${["lowering", "pause", "lift"][p]}`;
  }
  return u < 0 ? `${num(-u, 2)} s before the lift starts` : `${num(u, 2)} s into the lift`;
}

export const axisShort = (c: Pick<Comparison, "axis">, u: number) =>
  c.axis === "time_s" ? `${num(u, 2)} s` : c.axis === "height" ? `${Math.round(u * 100)} %` : axisWords(c, u).replace(" through the", "");

export const onsetWords = (c: Comparison, e: DivergenceEvent, system: UnitSystem) =>
  `${CHANNEL[e.channel].label} starts to differ ${c.axis === "time_s" ? "" : "at "}${axisWords(c, e.axis_value)}` +
  (e.peak_delta.value != null ? `: up to ${deltaWords(e.channel, e.peak_delta.value, c.unit, system)}` : "");
