import type { Evidence } from "@/contracts";
import { useUnits } from "@/ui";
import { quoted, theApp } from "./appName";
import { figure, NOT_AVAILABLE, partsOf } from "./noteText";

/** Text by an AI app with the measured figures put in. Each figure carries the number of its row in the evidence below. */
export function Words({ text, evidence, onFigure }: { text: string; evidence: Evidence[]; onFigure: (n: number) => void }) {
  const { measure } = useUnits();
  return partsOf(text).map((part, i) => {
    if (typeof part === "string") return part;
    const shown = figure(part, evidence, measure);
    if (!shown) return NOT_AVAILABLE;
    return (
      <button key={i} type="button" className="fig" onClick={() => onFigure(part)}>
        <span className="num">{shown.value}<small>{shown.unit}</small></span><sup><span className="visually-hidden">, figure </span>{part}</sup><span className="visually-hidden">: {evidence[part - 1]!.text}</span>
      </button>
    );
  });
}

/** Above anything an AI app suggested. Its reason is a quotation, so nobody takes it for a finding of this app. */
export function Suggested({ by, reason }: { by: string; reason?: string | null }) {
  return (
    <div className="by">
      <p>Suggested by {theApp(by)}{reason && ". Its reason, not checked by us:"}</p>
      {reason && <p dir="auto">{quoted(reason)}</p>}
    </div>
  );
}
