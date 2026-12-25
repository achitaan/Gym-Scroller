import type { ReactNode } from "react";
import { useUnits } from "@/ui";
import type { PanelProps } from "../boundary";
import type { DifferenceSummary, GhostRep, Measure } from "../contracts.gen";
import { axisToRaw, fullTravel, rawToAxis, rep } from "./axis";
import { thenShort } from "./shared";
import { axisShort, axisWords, CHANNEL, deltaWords, exceeds, num, onsetWords, showMeasure } from "./words";

const Shown = ({ m, signed, fallback }: { m: Measure | undefined; signed?: boolean; fallback?: ReactNode }) => {
  const { system } = useUnits(), s = m && showMeasure(m, system);
  if (!s) return <span className="gm-p-none">{fallback ?? m?.reason ?? "Not available"}</span>;
  return <span className="gm-p-val"><span className="num">{signed && (m?.value ?? 0) > 0 && Number(s.value) !== 0 ? "+" : ""}{s.value}</span>{s.sigma && <span className="num gm-p-pm">{"\u00b1"}{s.sigma}</span>} <small>{s.unit}</small></span>;
};

const ROWS: { key: keyof DifferenceSummary; label: string; of?: (r: GhostRep, share: number) => Measure | undefined }[] = [
  { key: "duration", label: "Lift duration", of: (r) => r.concentric_duration },
  { key: "mean_velocity", label: "Mean speed", of: (r) => r.mean_velocity },
  { key: "peak_velocity", label: "Peak speed", of: (r) => r.peak_velocity },
  { key: "sticking_velocity", label: "Slowest speed in the sticking region", of: (r) => r.sticking?.min_velocity },
  { key: "sticking_height", label: "Height of the slowest point", of: (r, share) => (r.sticking ? { value: r.sticking.min_height * share * 100, unit: "%" } : undefined) },
  { key: "rom", label: "Range of motion", of: (r) => r.rom },
  { key: "rom_percent", label: "Range of motion, relative" },
  { key: "drift", label: "Horizontal drift", of: (r) => r.drift },
  { key: "max_vertical_gap", label: "Largest vertical gap" },
  { key: "max_horizontal_gap", label: "Largest horizontal gap" },
  { key: "peak_acceleration", label: "Peak acceleration" },
];

export function DifferenceTable({ comparison: c, analyses }: PanelProps) {
  const now = rep(analyses, c.subject.ref), r = c.references[0], then = r && !c.band ? rep(analyses, r.ref) : undefined;
  // a missed rep's heights are shares of what it reached; put both on the completed rep's travel, like the difference
  const both = [now, then], share = (q: GhostRep) => fullTravel(q, both) ?? 1;
  return (
    <div className="gm-p">
      <table className="gm-p-table">
        <caption className="visually-hidden">Now minus {thenShort(c).toLowerCase()}, with one standard deviation</caption>
        <thead><tr><th scope="col">The lift</th><th scope="col" className="gm-p-wide">Now</th>{then && <th scope="col" className="gm-p-wide">Then</th>}<th scope="col">Difference</th><th scope="col">Against noise</th></tr></thead>
        <tbody>
          {ROWS.map(({ key, label, of }) => {
            const m = c.differences[key], same = (q: Measure | undefined) => (q && (key === "sticking_height" || q.unit === m.unit) ? q : undefined), clear = exceeds(m), has = m.value != null;
            return (
              <tr key={key} className={has ? undefined : "gm-p-row-none"}>
                <th scope="row">{label}</th>
                <td className="gm-p-wide">{of && now && <Shown m={same(of(now, share(now)))} fallback={"\u2013"} />}</td>
                {then && <td className="gm-p-wide">{of && <Shown m={same(of(then, share(then)))} fallback={"\u2013"} />}</td>}
                {has ? <><td><Shown m={m} signed /></td><td className={clear ? "gm-p-clear" : "gm-p-quiet"}>{clear == null ? "No uncertainty given" : clear ? <><i aria-hidden="true" />Clear</> : "Within noise"}</td></>
                  : <td colSpan={2} className="gm-p-none">{m.reason ?? "Not measured"}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="gm-p-foot">Now minus {c.band ? `the median of ${c.band.n} reps` : "then"}. {"\u00b1"} is one standard deviation. Clear means more than twice that.{now && then && now.rom.unit !== then.rom.unit ? " A rep measured in another unit shows no single value; the difference uses a shared unit." : ""}</p>
    </div>
  );
}

export function StickingPanel({ comparison: c, analyses, playhead }: PanelProps) {
  const curves = [c.subject, ...c.references].slice(0, 9);
  const missing = c.references.length + 1 - curves.length;
  return (
    <div className="gm-p">
      <div className="gm-p-stickhead" aria-hidden="true"><span>Height in the lift</span><span className="gm-p-ruler">{[0, 25, 50, 75, 100].map((v) => <b key={v} className="num" style={{ left: `${v}%` }}>{v}{v === 0 ? " %" : ""}</b>)}</span><span>Slowest</span><span>Lasts</span></div>
      <ul className="gm-p-sticks">
        {curves.map((q, i) => {
          const r = rep(analyses, q.ref), s = r?.sticking, tone = i ? "then" : "now", failed = r?.outcome === "failed", w = i ? thenShort(c) : "Now";
          const k = r ? fullTravel(r, curves.map((o) => rep(analyses, o.ref))) : 1, f = k ?? 1;
          const jump = () => {
            if (!s) return;
            const u = i ? rawToAxis(c, q.t, s.min_s) : null;
            const t = i ? (u == null ? null : axisToRaw(c, c.subject.t, u)) : s.min_s;
            if (t != null) playhead.seek(t);
          };
          const pct = (v: number) => `${Math.round(v * 100)}`;
          const name = <span className="gm-p-stickname"><i className={`gm-p-sw gm-p-sw-${tone}`} /><span>{w}<b>{q.label}</b>{failed && <em>Failed rep{s && k == null ? ". Heights are shares of what it reached" : ""}</em>}</span></span>;
          return (
            <li key={`${q.ref.recording_id}-${q.ref.rep}-${i}`}>
              {s ? (
                <button type="button" onClick={jump} aria-label={`${w}, ${q.label}: slows from ${pct(s.start_height * f)} to ${pct(s.end_height * f)} % of the lift height, slowest at ${pct(s.min_height * f)} %. Jump the video there.`}>
                  {name}
                  <span className="gm-p-track"><i className={`gm-p-b-${tone}`} style={{ left: `${s.start_height * f * 100}%`, width: `${Math.max(0.8, (s.end_height - s.start_height) * f * 100)}%` }} /><u style={{ left: `${s.min_height * f * 100}%` }} /><b className="num" style={{ left: `${s.min_height * f * 100}%` }}>{pct(s.min_height * f)} %</b></span>
                  <span className="gm-p-c3"><small>Slowest </small><Shown m={s.min_velocity} /></span>
                  <span className="gm-p-c4"><small>Lasts </small><span className="gm-p-val"><span className="num">{num(s.end_s - s.start_s, 2)}</span> <small>s</small></span></span>
                </button>
              ) : <div>{name}<span className="gm-p-none gm-p-stickless">{r ? (failed ? "The rep failed without a separate slow region before it stopped." : "No sticking region found: the bar did not slow and recover.") : "This rep is not loaded."}</span></div>}
            </li>
          );
        })}
      </ul>
      <p className="gm-p-foot">Bars span the part of the lift, by height, where the bar slows and recovers, or stops on a failed rep. The tick is the slowest point.{missing > 0 ? ` ${missing} more reps not shown.` : ""}</p>
    </div>
  );
}

export function DivergenceSummary({ comparison: c, playhead }: PanelProps) {
  const { system } = useUnits(), e = c.earliest;
  const list = [...c.channels].sort((a, b) => (a.onset?.subject_s ?? Infinity) - (b.onset?.subject_s ?? Infinity));
  return (
    <div className="gm-p gm-p-sum">
      {e ? (
        <p className="gm-p-lede">{onsetWords(c, e, system)}.<span>Holds for {num(e.sustained_s, 2)} s. Start known to {"\u00b1"}{num(e.onset_sigma_s, 2)} s.{e.height != null && c.axis !== "height" ? ` ${Math.round(e.height * 100)} % of the lift height.` : ""}</span></p>
      ) : <p className="gm-p-lede">No difference lasts beyond measurement noise.<span>Smaller differences may exist but this footage cannot separate them.</span></p>}
      <ul className="gm-p-onsets">
        {list.map(({ name, onset: o }) => (
          <li key={name}>{o ? (
            <button type="button" onClick={() => playhead.seek(o.subject_s)} aria-label={`${onsetWords(c, o, system)}. Jump the video there.`}>
              <span className="num" title={axisWords(c, o.axis_value)}>{axisShort(c, o.axis_value)}</span><span>{CHANNEL[name].label}</span><span className="gm-p-quiet">{o.peak_delta.value != null ? `up to ${deltaWords(name, o.peak_delta.value, c.unit, system)}` : ""}</span>
            </button>
          ) : <div><span className="num">{"\u2013"}</span><span>{CHANNEL[name].label}</span><span className="gm-p-quiet">No lasting difference</span></div>}</li>
        ))}
      </ul>
    </div>
  );
}
