import { useSyncExternalStore } from "react";
import type { Measure, UnitSystem } from "@/contracts";

export const KG_PER_LB = 0.45359237;
export const kgToLb = (kg: number) => kg / KG_PER_LB;
export const lbToKg = (lb: number) => lb * KG_PER_LB;

let current: UnitSystem = "metric";
const listeners = new Set<() => void>();

/** Called by the session layer. Everything that formats a load re-renders. */
export function setUnitSystem(next: UnitSystem) {
  if (next === current) return;
  current = next;
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};

export const formatNumber = (n: number, digits: number) =>
  n.toLocaleString("en", { minimumFractionDigits: 0, maximumFractionDigits: digits });

const fixed = (n: number, digits: number) =>
  n.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits }).replace("-", "\u2212");

export interface ShownMeasure { value: string; sigma: string | null; unit: string }

/** How a contract unit is shown: multiply by k, print with this many decimals. */
export function displayUnit(si: string, system: UnitSystem): { k: number; unit: string; digits: number } {
  let k = 1;
  let unit = si;
  let digits = 1;
  if (unit === "kg" || unit.startsWith("kg/")) {
    if (system === "imperial") { k = 1 / KG_PER_LB; unit = unit.replace("kg", "lb"); }
    digits = unit.includes("/") ? 2 : system === "imperial" ? 0 : 1;
  } else if (unit === "m") {
    k = system === "imperial" ? 39.3701 : 100;
    unit = system === "imperial" ? "in" : "cm";
  } else if (unit === "m/s") digits = 2;
  else if (unit === "s") digits = 2;
  else if (unit === "%" || unit === "deg") { digits = 0; if (unit === "deg") unit = "°"; }
  return { k, unit, digits };
}

/** "0.00" would read as certainty, so a small sigma is shown as below the last printed digit. */
const shownSigma = (sigma: number, digits: number) => {
  const last = 10 ** -digits;
  return sigma < last / 2 ? `<${fixed(last, digits)}` : fixed(sigma, digits);
};

/** SI value to what the reader sees. Precision follows the uncertainty the instrument can support. */
export function formatMeasure(m: Measure, system: UnitSystem): ShownMeasure | null {
  if (m.value == null) return null;
  const { k, unit, digits } = displayUnit(m.unit, system);
  return {
    value: fixed(m.value * k, digits),
    sigma: m.sigma != null ? shownSigma(Math.abs(m.sigma * k), digits) : null,
    unit,
  };
}

export function useUnits() {
  const system = useSyncExternalStore(subscribe, () => current, () => current);
  const imperial = system === "imperial";
  return {
    system,
    weightUnit: imperial ? "lb" : "kg",
    /** kg to display units, number */
    toDisplay: (kg: number) => (imperial ? kgToLb(kg) : kg),
    /** display units to kg */
    toKg: (shown: number) => (imperial ? lbToKg(shown) : shown),
    /** "182.5" without the unit */
    weightNumber: (kg: number) => formatNumber(imperial ? kgToLb(kg) : kg, imperial ? 0 : 1),
    /** "182.5 kg" */
    weight: (kg: number | null | undefined) =>
      kg == null ? "No weight" : `${formatNumber(imperial ? kgToLb(kg) : kg, imperial ? 0 : 1)} ${imperial ? "lb" : "kg"}`,
    measure: (m: Measure) => formatMeasure(m, system),
  };
}
