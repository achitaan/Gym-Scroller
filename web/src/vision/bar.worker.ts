import { BarTracker } from "./bar";
import { type Circle, type Region, findCircle, refineCircle } from "./circle";
import { grayFromRgba } from "./image";
import { serve } from "./rpc";

interface Frame { data: ArrayBuffer; w: number; h: number }
export type BarRequest =
  | { kind: "seed"; frame: Frame; t: number; seed: { x: number; y: number; radius: number } }
  | { kind: "track"; frame: Frame; t: number }
  | { kind: "circle"; frame: Frame; region: Region; minScore: number }
  | { kind: "refine"; frame: Frame; circle: Circle };

let tracker: BarTracker | null = null;

serve<BarRequest & { id: number }>((m) => {
  const g = grayFromRgba(new Uint8ClampedArray(m.frame.data), m.frame.w, m.frame.h);
  switch (m.kind) {
    case "seed":
      tracker = new BarTracker(g, m.seed, m.t);
      return null;
    case "track":
      if (!tracker) throw new Error("The tracker has no starting point.");
      return tracker.update(g, m.t);
    case "circle":
      return findCircle(g, m.region, m.minScore);
    case "refine":
      return refineCircle(g, m.circle);
  }
});
