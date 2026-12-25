import type { TrendVerdict } from "@/contracts";
import { TREND } from "./words";

const D = { up: "M3 13L13 3M6 3h7v7", level: "M2 8h12M10 4l4 4-4 4", downward: "M3 3l10 10M13 6v7H6", none: "M3 8h2M7 8h2M11 8h2" };
export const TrendGlyph = ({ verdict }: { verdict: TrendVerdict }) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d={D[TREND[verdict].glyph]} /></svg>
);
