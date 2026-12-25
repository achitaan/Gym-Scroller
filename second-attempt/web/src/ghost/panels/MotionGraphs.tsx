import { useMemo, useState } from "react";
import { Checkbox, useUnits } from "@/ui";
import type { PanelProps } from "../boundary";
import type { ChannelName } from "../contracts.gen";
import { phaseRegions, rep, stickingOnAxis } from "./axis";
import { type Line, Plot, type PlotProps, type StickMark } from "./Plot";
import { isNum, type Nums } from "./scale";
import { Key, thenShort, UnitNote, useInspect, useWidth } from "./shared";
import { axisShort, deltaWords, type Quantity, shownUnit } from "./words";

const since = (t: Nums, start: number | undefined) => {
  const t0 = start ?? t.find(isNum) ?? 0;
  return t.map((v) => (isNum(v) ? v - t0 : null));
};

export function MotionGraphs({ comparison: c, analyses, playhead }: PanelProps) {
  const { system } = useUnits();
  const [ref, width] = useWidth<HTMLDivElement>();
  const inspect = useInspect();
  const [accel, setAccel] = useState(false);
  const plots = useMemo(() => {
    const s = c.subject, r = c.references[0], b = c.band, now = rep(analyses, s.ref), then = r && !b ? rep(analyses, r.ref) : undefined;
    const end = thenShort(c), height = c.axis === "height";
    const line = (tone: Line["tone"], v: Nums, sigma: Nums | undefined, label: string): Line => ({ tone, v, sigma, end: label });
    const pair = (key: "x" | "y" | "v" | "a", sig: "sigma_pos" | "sigma_v" | "sigma_a"): Line[] => [
      line("now", s[key], s[sig], "Now"),
      ...(b && key === "x" ? [{ tone: "then" as const, v: b.x_med, lo: b.x_lo, hi: b.x_hi, end }]
        : b && key === "v" ? [{ tone: "then" as const, v: b.v_med, lo: b.v_lo, hi: b.v_hi, end }]
          : r && !b ? [line("then", r[key], r[sig], end)] : []),
    ];
    const ts = since(s.t, now?.concentric.start_s);
    const elapsed: Line[] = [line("now", ts, undefined, "Now"),
      ...(b ? [{ tone: "then" as const, v: b.t_med, lo: b.t_lo, hi: b.t_hi, end }] : r ? [line("then", since(r.t, then?.concentric.start_s), undefined, end)] : [])];
    const stick: StickMark[] = [];
    const sn = stickingOnAxis(c, s.t, now), st = r && then ? stickingOnAxis(c, r.t, then) : null;
    if (sn) stick.push({ tone: "now", ...sn });
    if (st) stick.push({ tone: "then", ...st });
    const onset = (ch: ChannelName) => {
      const e = c.channels.find((x) => x.name === ch)?.onset;
      return e ? { u: e.axis_value, label: `Departs at ${axisShort(c, e.axis_value)}${e.peak_delta.value != null ? `, up to ${deltaWords(ch, e.peak_delta.value, c.unit, system)}` : ""}` } : null;
    };
    const def = (title: string, q: Quantity, ch: ChannelName, lines: Line[], extra: Partial<PlotProps> = {}) =>
      ({ title, unit: shownUnit(c.unit, q, system), lines, onset: onset(ch), readDiff: lines.length > 1, ...extra });
    return [
      def("Bar speed", "speed", "velocity", pair("v", "sigma_v"), { stick, include: [0], height: 176 }),
      height ? def("Time since the lift started", "time", "elapsed", elapsed) : def("Height", "length", "vertical", pair("y", "sigma_pos")),
      def("Horizontal drift", "length", "horizontal", pair("x", "sigma_pos"), { note: "right is up", include: [0] }),
      ...(accel ? [def("Acceleration", "accel", "acceleration", pair("a", "sigma_a"), { include: [0] })] : []),
    ];
  }, [c, analyses, system, accel]);
  const regions = useMemo(() => phaseRegions(c, c.subject.t, rep(analyses, c.subject.ref)), [c, analyses]);
  return (
    <div className="gm-p">
      <div className="gm-p-bar"><Key c={c} band /><Checkbox checked={accel} onChange={setAccel}>Acceleration</Checkbox></div>
      <UnitNote c={c} />
      <div ref={ref}>
        {width > 0 && plots.map((p, i) => (
          <Plot key={p.title} {...p} c={c} playhead={playhead} inspect={inspect} width={width} regions={regions} regionLabels={i === 0} axis={i === plots.length - 1} height={p.height ?? 132} />
        ))}
      </div>
      <p className="gm-p-foot">{c.band ? "Shading on now is one standard deviation. " : "Shading is one standard deviation. "}Breaks are moments the bar was not observed. Press or drag anywhere to jump the video.</p>
    </div>
  );
}
