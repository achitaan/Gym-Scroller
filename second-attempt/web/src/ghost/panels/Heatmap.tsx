import { memo, useId, useMemo, useRef, useState } from "react";
import { useUnits } from "@/ui";
import type { PanelProps } from "../boundary";
import type { Comparison, DivergenceChannel } from "../contracts.gen";
import { axisTitle, phaseRegions, rawToAxis, rep, valueAt } from "./axis";
import { ZLegend } from "./BarPaths";
import { clamp, isNum, linear, linePath, nearestIndex, ticks } from "./scale";
import { Hatch, KEYS, useAxisInput, useInspect, usePaint, useWidth } from "./shared";
import { axisWords, CHANNEL, deltaWords, noiseWords, num, shownUnit, zBin } from "./words";

const ROW = 34, GAP = 2, TOP = 20;

/** Neighbouring columns of one colour become one rectangle. */
function cells(ch: DivergenceChannel) {
  const out: { a: number; b: number; bin: number | null }[] = [];
  ch.z.forEach((z, i) => {
    const bin = zBin(z, CHANNEL[ch.name].slowWhen), last = out[out.length - 1];
    if (last && last.bin === bin) last.b = i; else out.push({ a: i, b: i, bin });
  });
  return out;
}

const Rows = memo(function Rows({ c, left, width, hatch }: { c: Comparison; left: number; width: number; hatch: string }) {
  const g = c.grid, n = g.length, x = linear([g[0] ?? 0, g[n - 1] ?? 1], [left, width - 8]);
  const edge = (i: number) => (i <= 0 ? x(g[0]!) : i >= n ? x(g[n - 1]!) : x((g[i - 1]! + g[i]!) / 2));
  return (
    <>
      {c.channels.map((ch, r) => {
        const y = TOP + r * (ROW + GAP), mid = y + ROW / 2, slow = CHANNEL[ch.name].slowWhen;
        // The trace repeats the sign by position: above the centre line = the "faster / higher" side.
        const trace = ch.z.map((z) => (isNum(z) ? -slow * clamp(z, -8, 8) : null));
        return (
          <g key={ch.name}>
            {cells(ch).map((q) => <rect key={q.a} x={edge(q.a)} width={Math.max(0.5, edge(q.b + 1) - edge(q.a) + 0.3)} y={y} height={ROW} className={q.bin == null ? "" : `gm-p-zc gm-p-z${q.bin}`} fill={q.bin == null ? `url(#${hatch})` : undefined} />)}
            <path className="gm-p-trace" d={linePath(g, trace, x, (v) => mid - (v / 8) * (ROW / 2 - 4))} />
            <text className="gm-p-rowname" x={0} y={mid + 4}>{CHANNEL[ch.name].label}</text>
            {ch.onset && <g transform={`translate(${x(ch.onset.axis_value)} ${y})`}><line className="gm-p-onset" y1={0} y2={ROW} /><path className="gm-p-flag" d="M-5 0h10l-5 7Z" /></g>}
          </g>
        );
      })}
    </>
  );
});

export function DivergenceHeatmap({ comparison: c, analyses, playhead }: PanelProps) {
  const { system } = useUnits();
  const [ref, width] = useWidth<HTMLDivElement>();
  const inspect = useInspect(), hatch = useId().replace(/:/g, "");
  const [row, setRow] = useState(() => Math.max(0, c.channels.findIndex((q) => q.name === (c.earliest?.channel ?? "velocity"))));
  const left = width < 500 ? 84 : 104, n = c.channels.length, g = c.grid, bottom = TOP + n * (ROW + GAP), h = bottom + 34;
  const x = linear([g[0] ?? 0, g[g.length - 1] ?? 1], [left, width - 8]);
  const head = useRef<SVGLineElement>(null), look = useRef<SVGRectElement>(null), tip = useRef<HTMLDivElement>(null), root = useRef<HTMLDivElement>(null);
  const input = useAxisInput(c, playhead, inspect, (px) => clamp(x.invert(px), ...x.domain),
    (py) => setRow(clamp(Math.floor((py - TOP) / (ROW + GAP)), 0, n - 1)), (d) => { setRow((r) => clamp(r + d, 0, n - 1)); if (inspect.u == null) inspect.set(rawToAxis(c, c.subject.t, playhead.get().t) ?? x.domain[0]); });
  const regions = useMemo(() => phaseRegions(c, c.subject.t, rep(analyses, c.subject.ref)), [c, analyses]);

  usePaint(playhead, inspect, () => {
    const here = rawToAxis(c, c.subject.t, playhead.get().t), u = inspect.u ?? here, ch = c.channels[row];
    if (head.current) { head.current.style.display = here == null ? "none" : ""; if (here != null) head.current.setAttribute("transform", `translate(${x(here).toFixed(2)} 0)`); }
    if (look.current) { look.current.style.display = inspect.u == null ? "none" : ""; if (inspect.u != null) { look.current.setAttribute("x", String(x(inspect.u) - 3)); look.current.setAttribute("y", String(TOP + row * (ROW + GAP) - 1)); } }
    if (!ch || !tip.current) return;
    tip.current.hidden = inspect.u == null;
    if (u == null) return;
    const d = valueAt(g, ch.delta, u), z = ch.z[nearestIndex(g, u)], s = valueAt(g, ch.sigma, u), q = shownUnit(c.unit, CHANNEL[ch.name].q, system);
    const where = axisWords(c, u);
    const what = d == null || !isNum(z) ? "Not observed in both reps here." : `${deltaWords(ch.name, d, c.unit, system)}, ${noiseWords(z, d, s ?? undefined)}`;
    const sig = d != null && s != null ? `Difference ${num(d * q.k, q.digits, true)} \u00b1${num(s * q.k, q.digits)} ${q.unit}` : "";
    const [a, b, e] = Array.from(tip.current.children);
    a!.textContent = `${CHANNEL[ch.name].label}, ${where}`; b!.textContent = what; e!.textContent = sig;
    const px = x(u), w = Math.min(270, width - 8);
    tip.current.style.width = `${w}px`;
    tip.current.style.left = `${clamp(px - w / 2, 0, width - w)}px`;
    tip.current.style.top = `${TOP + (row + 1) * (ROW + GAP) + 6}px`;
    root.current?.setAttribute("aria-valuenow", u.toFixed(3));
    root.current?.setAttribute("aria-valuetext", `${CHANNEL[ch.name].label}, ${where}: ${what}. ${sig}`);
  });

  if (!n) return <p className="gm-p-note">No channel could be compared between these reps.</p>;
  const xt = c.axis === "phase" ? [] : ticks(...x.domain, width < 500 ? 4 : 8), step = xt.length > 1 ? xt[1]! - xt[0]! : 1;
  return (
    <div className="gm-p">
      <div ref={ref} className="gm-p-side">
        {width > 0 && (
          <div ref={root} className="gm-p-hit" tabIndex={0} role="slider" aria-label={`Differences against measurement noise, ${n} rows. Up and down change the row. ${KEYS}`} aria-valuemin={x.domain[0]} aria-valuemax={x.domain[1]} aria-valuenow={x.domain[0]} {...input}>
            <svg width={width} height={h} aria-hidden="true">
              <defs><Hatch id={hatch} /></defs>
              {regions.map((r) => <g key={r.name}>{r.u0 > x.domain[0] && <line className="gm-p-phase-edge" x1={x(r.u0)} x2={x(r.u0)} y1={6} y2={TOP} />}{x(r.u1) - x(r.u0) > r.label.length * 6.6 && <text className="gm-p-tick" x={x(r.u0) + 4} y={13}>{r.label}</text>}</g>)}
              <Rows c={c} left={left} width={width} hatch={hatch} />
              <rect ref={look} className="gm-p-cell" width={6} height={ROW + 2} />
              <line ref={head} className="gm-p-headline" y1={TOP - 4} y2={bottom} />
              {xt.map((t) => <text key={t} className="gm-p-tick num" x={x(t)} y={bottom + 13} textAnchor={t === x.domain[0] ? "start" : t === x.domain[1] ? "end" : "middle"}>{c.axis === "height" ? Math.round(t * 100) : num(t, step < 0.5 ? 2 : step < 1 ? 1 : 0)}</text>)}
              <text className="gm-p-tick" x={(left + width) / 2} y={h - 3} textAnchor="middle">{axisTitle(c)}</text>
            </svg>
          </div>
        )}
        <div ref={tip} className="gm-p-tip" hidden><span className="gm-p-tip-where" /><strong /><span className="num gm-p-tip-sig" /></div>
      </div>
      <ZLegend less="Slower, later, lower, left" more="Faster, earlier, higher, right" missing />
      <p className="gm-p-foot">Colour is the size of the difference in multiples of the measurement noise. Differences too small to matter in practice stay grey. A flag marks where a difference starts and stays.</p>
    </div>
  );
}
