import type { CallGuess, Caller } from "@/contracts";
import { Light } from "@/ui/Plates";
import { percent } from "@/ui/words";
import { key, list, nameOf } from "./words";

/** One shape per caller, so nothing depends on colour. They nest when two callers gave the same number. */
export function Mark({ by, size = 20 }: { by: Caller["by"]; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true">
      {by === "you" ? <circle cx="10" cy="10" r="4.500" fill="var(--ink)" />
        : by === "app" ? <rect x="3.500" y="3.500" width="13" height="13" fill="none" stroke="var(--ink)" strokeWidth="2" />
          : <path d="M10 0.700L19.300 10 10 19.300 0.700 10z" fill="none" stroke="var(--ink)" strokeWidth="1.700" />}
    </svg>
  );
}

/** What the two ends of a line mean. The spoken text of the control or the picture says it too. */
export const Ends = () => <p className="call-ends" aria-hidden="true"><span>Sure miss</span><span>Even</span><span>Sure make</span></p>;

const inWords = (guesses: CallGuess[]) => list(guesses.map((g, i) => `${nameOf(g.caller, i === 0)} ${percent(g.p_make)}`));

/** Everybody's number on one line from a sure miss to a sure make. Once the set is done, a light stands at the end that came true. */
export function Scale({ guesses, made }: { guesses: CallGuess[]; made?: boolean }) {
  return (
    <div className="call-scale" role="img" aria-label={`${inWords(guesses)}${made == null ? "" : made ? ". Made" : ". Missed"}`}>
      <span className="call-end">{made === false && <Light result="miss" size={20} />}</span>
      <div className="call-line">
        <i style={{ left: "50%" }} />
        {guesses.map((g) => <span key={key(g.caller)} className={g.counts === false ? "call-at late" : "call-at"} style={{ left: `${g.p_make * 100}%` }}><Mark by={g.caller.by} /></span>)}
      </div>
      <span className="call-end">{made && <Light result="make" size={20} />}</span>
    </div>
  );
}
