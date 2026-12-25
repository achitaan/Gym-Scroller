import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SetAnalysis } from "@/contracts";
import { Button } from "@/ui";
import { referenceInClip } from "./math";
import type { Playhead } from "./playhead";
import { BLIP_S, edgesBetween, HOLD_S, noteAt, openSpeaker, scoreOf, type Speaker, stage } from "./sound";
import { OUTCOME_LABEL } from "./VelocityTrace";
import "./hear.css";

const BLOCKED = "Your browser did not start the sound. Tap again.";
/** The switch on the side of an iPhone mutes web audio but not videos, which looks like a fault here. */
const SILENT = /iPhone/.test(navigator.userAgent) ? " If you hear nothing, check the silent switch." : "";
const supported = () => typeof AudioContext !== "undefined";

function useSpeaker() {
  const speaker = useRef<Speaker | null>(null);
  const turn = useRef(0);        // a close or unmount while the browser is still starting the sound must win
  const close = useCallback(() => {
    turn.current++;
    speaker.current?.close();
    speaker.current = null;
  }, []);
  const open = useCallback(async () => {
    close();
    const mine = turn.current;
    const made = await openSpeaker();
    if (mine !== turn.current) {
      made.close();
      return null;
    }
    speaker.current = made;
    return made;
  }, [close]);
  useEffect(() => close, [close]);
  return { speaker, open, close };
}

/** The bar's speed as a tone on the shared clock. Off until tapped. */
export function HearLift({ analysis, head, playing }: { analysis: SetAnalysis; head: Playhead; playing: boolean }) {
  const score = useMemo(() => scoreOf(analysis), [analysis]);
  const { speaker, open, close } = useSpeaker();
  const [on, setOn] = useState(false);
  const [failed, setFailed] = useState(false);
  const moving = useRef(playing);

  useEffect(() => {
    moving.current = playing;
    if (!playing) speaker.current?.synth.play(null);
  }, [playing, speaker]);

  useEffect(() => {
    if (!on || !score) return;
    let last = head.time;
    const off = head.subscribe((time) => {
      const synth = speaker.current?.synth;
      const from = last;
      last = time;
      if (!synth || stage.solo || document.hidden) return;
      // Moved by hand, the clip answers with a short note, so that a key press tells the speed at that frame.
      synth.play(noteAt(score, time), undefined, moving.current ? HOLD_S : BLIP_S);
      if (moving.current) edgesBetween(score.reps, from, time).forEach((edge) => synth.tick(edge));
    });
    const hide = () => { if (document.hidden) speaker.current?.synth.play(null); };
    document.addEventListener("visibilitychange", hide);
    return () => {
      off();
      document.removeEventListener("visibilitychange", hide);
    };
  }, [on, score, head, speaker]);

  if (!score || !supported()) return null;
  const toggle = async () => {
    setFailed(false);
    if (on) {
      close();
      setOn(false);
      return;
    }
    try {
      if (await open()) setOn(true);
    } catch {
      setFailed(true);
    }
  };
  const top = score.metric ? `${score.top.toFixed(2)} m/s, the fastest moment of this set` : "the fastest moment of this set";
  return (
    <div className="hear">
      <Button variant="secondary" size="sm" className="hear-btn" aria-pressed={on} onClick={toggle}>Hear the bar</Button>
      <p role="status">
        {failed ? BLOCKED : on
          ? `Sound is on. The tone rises with bar speed and sinks where the bar slows. The highest note is ${top}. The way down is lower and softer. Silent between reps and where the bar was not seen.${SILENT}`
          : "Turns bar speed into a tone while the clip plays."}
      </p>
    </div>
  );
}

const LEAD_S = 0.6;         // time to read, or to hear a screen reader say, which rep comes next
const EQUAL = "The length of that earlier rep is not stored with this set, so both are played equally long.";

/** The best rep, then the one that broke, as two tones on one scale. The same finding as the chart, for the ear. */
export function HearBoth({ analysis }: { analysis: SetAnalysis }) {
  const cmp = analysis.comparison;
  const subject = analysis.reps.find((r) => r.index === cmp?.subject_rep);
  const { open, close } = useSpeaker();
  const [step, setStep] = useState<"idle" | "first" | "second" | "failed">("idle");
  const timers = useRef<number[]>([]);
  const stop = useCallback(() => {
    timers.current.forEach(clearTimeout);
    timers.current = [];
    stage.solo = false;
    close();
    setStep("idle");
  }, [close]);
  const busy = step === "first" || step === "second";
  useEffect(() => {
    if (!busy) return;
    const hide = () => { if (document.hidden) stop(); };
    document.addEventListener("visibilitychange", hide);
    return () => document.removeEventListener("visibilitychange", hide);
  }, [busy, stop]);
  useEffect(() => () => {
    timers.current.forEach(clearTimeout);
    stage.solo = false;
  }, []);

  const top = Math.max(0, ...[...(cmp?.reference_velocity ?? []), ...(cmp?.subject_velocity ?? [])].map((v) => v ?? 0));
  if (!cmp || !subject || !supported() || top <= 0) return null;
  const reference = referenceInClip(analysis);
  const seconds = (r: typeof subject) => r.concentric.end_s - r.concentric.start_s;
  const [first, second] = [seconds(reference ?? subject), seconds(subject)];
  const label = cmp.reference_label;
  const other = `Rep ${subject.index}, ${OUTCOME_LABEL[subject.outcome]}`;

  const start = async () => {
    try {
      stage.solo = true;
      setStep("first");
      const made = await open();
      if (!made) return;
      const { ctx, synth } = made;
      const at = ctx.currentTime + LEAD_S;
      const then = at + first + LEAD_S + 0.4;
      synth.curve(cmp.reference_velocity, top, at, first);
      synth.curve(cmp.subject_velocity, top, then, second);
      const after = (time: number, fn: () => void) => timers.current.push(window.setTimeout(fn, (time - ctx.currentTime) * 1000));
      after(at + first + 0.3, () => setStep("second"));
      after(then + second + 0.3, stop);
    } catch {
      stop();
      setStep("failed");
    }
  };
  return (
    <div className="viz hear hear-both">
      <Button variant="secondary" size="sm" onClick={busy ? stop : start}>{busy ? "Stop" : "Hear both"}</Button>
      <ol>
        <li data-on={step === "first" || undefined}><i className="viz-swatch viz-swatch-ref" /><span>{label}</span><span className="hear-s">{step === "first" ? "playing" : `${first.toFixed(1)} s`}</span></li>
        <li data-on={step === "second" || undefined}><i className="viz-swatch viz-swatch-sub" /><span>{other}</span><span className="hear-s">{step === "second" ? "playing" : `${second.toFixed(1)} s`}</span></li>
      </ol>
      <p>
        {step === "failed" ? BLOCKED : `The way up of both reps, one after the other. The higher the tone, the faster the bar. The highest note is ${top.toFixed(2)} m/s.${SILENT}`}
        {!reference && ` ${EQUAL}`}
      </p>
      <span role="status" className="visually-hidden">{step === "first" ? `Playing: ${label}` : step === "second" ? `Playing: ${other}` : step === "failed" ? BLOCKED : ""}</span>
    </div>
  );
}
