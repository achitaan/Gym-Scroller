import { PoseEstimator } from "./pose";
import { serve } from "./rpc";

export type PoseRequest = { kind: "load" } | { kind: "detect"; image: ImageData; stepMs: number };

let estimator: PoseEstimator | null = null;

serve<PoseRequest & { id: number }>(async (m) => {
  if (m.kind === "load") {
    estimator ??= await PoseEstimator.load(true);
    return estimator.delegate;
  }
  return estimator!.detect(m.image, m.stepMs);
});
