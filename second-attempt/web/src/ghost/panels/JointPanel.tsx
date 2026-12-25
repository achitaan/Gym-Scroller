import { useMemo } from "react";
import type { PanelProps } from "../boundary";
import type { JointComparison } from "../contracts.gen";
import { phaseRegions, rep } from "./axis";
import { Plot } from "./Plot";
import { extent, isNum } from "./scale";
import { type Inspect, Key, thenShort, useInspect, useWidth } from "./shared";

const DEG = { k: 1, unit: "\u00b0", digits: 0 };

function Joint({ j, w, panel, inspect }: { j: JointComparison; w: number; panel: PanelProps; inspect: Inspect }) {
  const { comparison: c, analyses, playhead } = panel;
  const regions = useMemo(() => phaseRegions(c, c.subject.t, rep(analyses, c.subject.ref)), [c, analyses]);
  const { lines, diff } = useMemo(() => {
    // sigma_deg belongs to the difference; one curve carries about 1/sqrt(2) of it.
    const each = j.subject_deg.map(() => j.sigma_deg / Math.SQRT2);
    return {
      lines: [{ tone: "now" as const, v: j.subject_deg, sigma: each, end: "Now" }, { tone: "then" as const, v: j.reference_deg, sigma: each, end: thenShort(c) }],
      diff: [{ tone: "diff" as const, v: j.delta_deg }],
    };
  }, [j, c]);
  const common = { c, playhead, inspect, width: w, regions, axis: true, height: 120, unit: DEG };
  const name = j.name.charAt(0).toUpperCase() + j.name.slice(1).replace(/_/g, " ");
  // At least 40 degrees of axis, so pose jitter on a still joint does not look like movement.
  const mid = (([a, b]) => (a + b) / 2)(extent([j.subject_deg, j.reference_deg], 0));
  return (
    <div className="gm-p-joint">
      <Plot {...common} title={`${name} angle`} lines={lines} include={[mid - 20, mid + 20]} regionLabels />
      <Plot {...common} title={`${name} difference`} note={`\u00b1${Math.round(j.sigma_deg)}\u00b0`} lines={diff} noise={2 * j.sigma_deg} regionLabels />
    </div>
  );
}

export function JointPanel(panel: PanelProps) {
  const c = panel.comparison, [ref, width] = useWidth<HTMLDivElement>(), inspect = useInspect();
  const seen = c.joints.filter((j) => j.delta_deg.some(isNum));
  const w = width >= 860 ? Math.floor((width - 32) / 2) : width;
  return (
    <div className="gm-p">
      {seen.length > 0 && <><Key c={c} /><p className="gm-p-note">Estimated from 2-D pose. The camera sees a projection, so read these as shape, not as true joint angles.</p></>}
      <div ref={ref}>{width > 0 && seen.map((j) => <Joint key={j.name} j={j} w={w} panel={panel} inspect={inspect} />)}</div>
      {seen.length > 0 ? <p className="gm-p-foot">The grey zone is twice the uncertainty; differences inside it are not reliable.</p>
        : <p className="gm-p-note">No joint angles: the body was not visible clearly enough in both reps.</p>}
    </div>
  );
}
