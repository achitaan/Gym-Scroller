import { useId, useState } from "react";
import { Button } from "@/ui";
import { Ends } from "./Scale";
import { chanceWords, EASE, HIGHEST, inTwenty, LOWEST } from "./words";

const START = 50;

/** The lifter's own chance. Starts in the middle, because any other start would suggest an answer. */
export function NumberInput({ busy, onGive }: { busy: boolean; onGive: (chance: number) => void }) {
  const id = useId();
  const [value, setValue] = useState(START);
  const move = (by: number) => setValue((v) => Math.min(HIGHEST, Math.max(LOWEST, Math.round((v + by) / EASE) * EASE)));
  return (
    <form className="call-number" onSubmit={(e) => { e.preventDefault(); if (!busy) onGive(value / 100); }}>
      <label htmlFor={id}>How likely are you to make it?</label>
      <p className="call-value"><output htmlFor={id} className="num">{value}<small>%</small></output><span><strong>{chanceWords(value)}</strong><span className="muted">You would make it {inTwenty(value)}.</span></span></p>
      <div className="call-slide">
        <button type="button" className="call-step" onClick={() => move(-EASE)} disabled={value <= LOWEST} aria-label={`${EASE} percent less`}>−{EASE}</button>
        <div>
          <input
            id={id} type="range" min={LOWEST} max={HIGHEST} step={1} value={value} onChange={(e) => setValue(Number(e.target.value))}
            aria-valuetext={`${value} percent. ${chanceWords(value)}.`}
          />
          <Ends />
        </div>
        <button type="button" className="call-step" onClick={() => move(EASE)} disabled={value >= HIGHEST} aria-label={`${EASE} percent more`}>+{EASE}</button>
      </div>
      <Button type="submit" block busy={busy}>Give {value}%</Button>
      <p className="quiet">You cannot change it afterwards. The other numbers appear once yours is in.</p>
    </form>
  );
}
