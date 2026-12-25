import "@fontsource-variable/archivo/wdth.css";
import "@/styles/tokens.css";
import "@/styles/base.css";
import "../../ghost.css";
import { type ReactNode, StrictMode, useEffect, useMemo } from "react";
import { createRoot } from "react-dom/client";
import type { Comparison, RecordingAnalysis } from "../../contracts.gen";
import { Playhead, usePlayhead } from "../../playhead";
import { BarPaths, DifferenceTable, DivergenceHeatmap, DivergenceSummary, JointPanel, MotionGraphs, rep, StickingPanel } from "../index";

/** Dev gallery on SYNTHETIC tracks run through the real compare(). ?case=time&theme=dark&only=heatmap */
interface Fixture { analyses: Record<string, RecordingAnalysis>; cases: Record<string, { comparison: Comparison }> }
const q = new URLSearchParams(location.search);
document.documentElement.dataset.theme = q.get("theme") ?? "light";

function Clock({ p }: { p: Playhead }) { return <p className="num" id="clock" style={{ fontSize: 24 }}>{usePlayhead(p).t.toFixed(3)}</p>; }

function Gallery({ f }: { f: Fixture }) {
  const name = q.get("case") ?? "time", c = f.cases[name]!.comparison;
  const p = useMemo(() => {
    const r = rep(f.analyses, c.subject.ref)!, h = new Playhead(r.start_s, r.end_s);
    h.seek(r.concentric.start_s + 0.6);
    return h;
  }, [c, f]);
  useEffect(() => { Object.assign(window, { playhead: p }); }, [p]);
  const props = { comparison: c, analyses: f.analyses, playhead: p }, only = q.get("only");
  const list: [string, ReactNode][] = [
    ["summary", <DivergenceSummary {...props} />], ["graphs", <MotionGraphs {...props} />], ["heatmap", <DivergenceHeatmap {...props} />],
    ["paths", <BarPaths {...props} />], ["sticking", <StickingPanel {...props} />], ["table", <DifferenceTable {...props} />], ["joints", <JointPanel {...props} />],
  ];
  return (
    <div className="page gm">
      <p className="small">Synthetic data, dev only. {Object.keys(f.cases).map((k) => <a key={k} href={`?case=${k}&theme=${document.documentElement.dataset.theme}`} style={{ marginRight: 10 }}>{k}</a>)}</p>
      <Clock p={p} />
      <p className="small">{c.headline}</p>
      {list.filter(([k]) => !only || k === only).map(([k, el]) => <section key={k} id={k} style={{ marginTop: 36 }}><h2 style={{ marginBottom: 12 }}>{k}</h2>{el}</section>)}
    </div>
  );
}
fetch("/fixture.json").then((r) => r.json()).then((f: Fixture) => createRoot(document.getElementById("root")!).render(<StrictMode><Gallery f={f} /></StrictMode>));
