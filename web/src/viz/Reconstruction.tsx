import { useEffect, useRef, useState } from "react";
import type { SetAnalysis } from "@/contracts";
import { indexAt, jointsOf, referenceInClip } from "./math";
import { type Playhead, usePlayhead } from "./playhead";
import type { LiftScene, View } from "./scene";
import "./viz.css";

const VIEWS: { value: View; label: string }[] = [
  { value: "side", label: "Side" },
  { value: "angle", label: "45\u00b0" },
  { value: "front", label: "Front" },
];

const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** three.js is only fetched when this mounts. */
export default function Reconstruction({ analysis, head }: { analysis: SetAnalysis; head: Playhead }) {
  const host = useRef<HTMLDivElement>(null);
  const scene = useRef<LiftScene | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "unavailable">("loading");
  const [view, setView] = useState<View>("angle");
  const recon = analysis.reconstruction!;
  const cmp = analysis.comparison;
  const subject = analysis.reps.find((r) => r.index === cmp?.subject_rep);
  const hasGhost = referenceInClip(analysis) != null;
  const ghost = usePlayhead(head, (t) => hasGhost && !!subject && t >= subject.concentric.start_s && t <= subject.concentric.end_s);

  useEffect(() => {
    let live = true;
    let stop = () => {};
    void import("./scene")
      .then(({ LiftScene }) => {
        if (!live || !host.current) return;
        const s = new LiftScene(host.current, analysis, "3D view of the lifter and bar. Drag, or use the left and right arrow keys, to turn it.");
        scene.current = s;
        s.setTime(head.time);
        const off = head.subscribe((t) => s.setTime(t));
        const mo = new MutationObserver(s.applyTheme);
        mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
        stop = () => {
          off();
          mo.disconnect();
          s.dispose();
          scene.current = null;
        };
        setState("ready");
      })
      .catch(() => live && setState("unavailable"));
    return () => {
      live = false;
      stop();
    };
  }, [analysis, head]);

  return (
    <div className="viz recon">
      <div ref={host} className="recon-host" />
      {state === "unavailable" ? (
        <Fallback analysis={analysis} head={head} />
      ) : (
        <div className="recon-views" role="group" aria-label="Camera angle">
          {VIEWS.map((v) => (
            <button key={v.value} type="button" aria-pressed={v.value === view} onClick={() => { setView(v.value); scene.current?.setView(v.value, !calm()); }}>
              {v.label}
            </button>
          ))}
        </div>
      )}
      {state !== "unavailable" && <p className="recon-note" title={recon.note}>
        {state === "loading" ? "Loading 3D view" : ghost ? `Depth is estimated from one camera. Blue is rep ${cmp!.reference_rep} at the same time into its ascent.` : "Depth is estimated from one camera."}
      </p>}
    </div>
  );
}

function Fallback({ analysis, head }: { analysis: SetAnalysis; head: Playhead }) {
  const frames = analysis.reconstruction!.frames;
  const text = usePlayhead(head, (t) => {
    const f = frames[indexAt(frames.map((x) => x.t), t)];
    const j = f && jointsOf(f);
    const hip = j?.[23] ?? j?.[24];
    const knee = j?.[25] ?? j?.[26];
    const heights = hip && knee ? `Hips are about ${Math.round(Math.abs(hip[1] - knee[1]) * 100)} cm ${hip[1] >= knee[1] ? "above" : "below"} the knees (estimated).` : "Hips or knees were not visible in this frame.";
    return `At ${t.toFixed(1)} s. ${heights}`;
  });
  return (
    <div className="recon-fallback">
      <strong>This browser cannot draw the 3D view</strong>
      <p>WebGL is off or not supported. The speed trace and bar path hold the same measurements.</p>
      <p>{text}</p>
    </div>
  );
}
