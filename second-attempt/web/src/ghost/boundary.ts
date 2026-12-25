import type { Comparison, RecordingAnalysis } from "./contracts.gen";
import type { Playhead } from "./playhead";

/** Props every analysis panel receives. analyses is keyed by recording id. */
export interface PanelProps {
  comparison: Comparison;
  analyses: Record<string, RecordingAnalysis>;
  playhead: Playhead;
}
/* panels/index.tsx (UI-B) exports, all React components taking PanelProps:
   MotionGraphs, BarPaths, DivergenceHeatmap, JointPanel, StickingPanel, DifferenceTable, DivergenceSummary
   and:  bandColor(v, vmin, vmax, theme) -> css colour for velocity-coloured trajectories (stage uses it too)
         rep(analyses, ref) -> GhostRep | undefined ; sampleAt(series_t, series_v, t) -> number | null            */
