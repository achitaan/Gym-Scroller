import { memo, useId, useRef } from "react";
import type { Comparison } from "../contracts.gen";
import type { Playhead } from "../playhead";
import { axisTitle, rawToAxis, type Region, valueAt } from "./axis";
import { clamp, extent, isNum, linear, linePath, type Nums, offset, ribbonPath, ticks } from "./scale";
import { type Inspect, KEYS, thenShort, useAxisInput, usePaint } from "./shared";
import { axisWords, num, type Shown } from "./words";

export interface Line { tone: "now" | "then" | "diff"; v: Nums; sigma?: Nums; lo?: Nums; hi?: Nums; end?: string }
export interface StickMark { tone: "now" | "then"; u0: number; um: number; u1: number }
export interface PlotProps {
  c: Comparison; playhead: Playhead; inspect: Inspect; width: number; height?: number;
  title: string; note?: string; unit: Shown; lines: Line[]; regions?: Region[]; regionLabels?: boolean; axis?: boolean;
  stick?: StickMark[]; onset?: { u: number; label: string } | null; include?: number[]; noise?: number; readDiff?: boolean;
}
export const M = { l: 44, r: 44 };

type StaticProps = Omit<PlotProps, "playhead" | "inspect" | "title" | "note" | "readDiff"> & { top: number; h: number; plotH: number; y: ReturnType<typeof linear>; id: string };

const Static = memo(function Static(p: StaticProps) {
  const { c, width, lines, unit, regions = [], stick = [], onset, top, h, plotH, y, id } = p;
  const g = c.grid, x = linear([g[0] ?? 0, g[g.length - 1] ?? 1], [M.l, width - M.r]);
  const y1 = top + plotH;
  const xt = c.axis === "phase" ? [] : ticks(x.domain[0], x.domain[1], width < 500 ? 4 : 8);
  const yt = ticks(y.domain[0] * unit.k, y.domain[1] * unit.k, plotH < 90 ? 2 : 4);
  const dec = yt.length > 1 ? Math.max(0, Math.min(3, -Math.floor(Math.log10(yt[1]! - yt[0]!) + 1e-9))) : unit.digits;
  // Labels at the line ends, pushed apart when the lines finish together.
  const ends = lines.flatMap((l) => {
    let k = l.v.length - 1;
    while (k >= 0 && !isNum(l.v[k])) k--;
    return l.end && k >= 0 ? [{ l, px: x(g[k]!), py: y(l.v[k]!), ty: y(l.v[k]!) }] : [];
  }).sort((a, b) => a.py - b.py);
  const [e0, e1] = ends;
  if (e0 && e1 && Math.abs(e0.px - e1.px) < 40 && e1.ty - e0.ty < 14) {
    const mid = (e0.ty + e1.ty) / 2;
    e0.ty = mid - 7; e1.ty = mid + 7;
  }
  return (
    <>
      <defs><clipPath id={id}><rect x={M.l} y={top} width={Math.max(0, width - M.l - M.r)} height={plotH} /></clipPath></defs>
      {regions.map((r) => (
        <g key={r.name}>
          {r.name !== "concentric" && <rect className="gm-p-phase" x={x(r.u0)} width={x(r.u1) - x(r.u0)} y={top} height={plotH} />}
          {r.u0 > x.domain[0] && <line className="gm-p-phase-edge" x1={x(r.u0)} x2={x(r.u0)} y1={p.regionLabels ? 4 : top} y2={y1} />}
          {p.regionLabels && x(r.u1) - x(r.u0) > r.label.length * 6.6 && <text className="gm-p-tick" x={x(r.u0) + 4} y={14}>{r.label}</text>}
        </g>
      ))}
      {yt.map((t) => (
        <g key={t}>
          <line className={t === 0 ? "gm-p-zero" : "gm-p-grid"} x1={M.l} x2={width - M.r} y1={y(t / unit.k)} y2={y(t / unit.k)} />
          <text className="gm-p-tick num" x={M.l - 7} y={y(t / unit.k) + 4} textAnchor="end">{num(t, dec)}</text>
        </g>
      ))}
      {p.noise != null && <rect className="gm-p-noise" x={M.l} width={Math.max(0, width - M.l - M.r)} y={y(p.noise)} height={Math.max(0, y(-p.noise) - y(p.noise))} />}
      <g clipPath={`url(#${id})`}>
        {lines.map((l) => {
          const lo = l.lo ?? (l.sigma && offset(l.v, l.sigma, -1)), hi = l.hi ?? (l.sigma && offset(l.v, l.sigma, 1));
          return lo && hi ? <path key={l.tone} className={`gm-p-ribbon gm-p-f-${l.tone}`} d={ribbonPath(g, lo, hi, x, y)} /> : null;
        })}
        {[...lines].reverse().map((l) => <path key={l.tone} className={`gm-p-line gm-p-s-${l.tone}`} d={linePath(g, l.v, x, y)} />)}
      </g>
      {stick.map((s, i) => {
        const v = valueAt(g, lines.find((l) => l.tone === s.tone)?.v ?? [], s.um), ly = y1 - 5 - (stick.length - 1 - i) * 6;
        const a = x(clamp(s.u0, ...x.domain)), b = x(clamp(s.u1, ...x.domain));
        return (
          <g key={s.tone}>
            <line className={`gm-p-stick gm-p-s-${s.tone}`} x1={a} x2={Math.max(b, a + 2)} y1={ly} y2={ly} />
            {v != null && <circle className={`gm-p-min gm-p-s-${s.tone}`} cx={x(s.um)} cy={y(v)} r={4.5} />}
            {i === 0 && <text className="gm-p-tick gm-p-halo" x={a} y={ly - 8}>Sticking region</text>}
          </g>
        );
      })}
      {onset && (() => {
        const ox = x(onset.u), fits = (s: string, room: number) => s.length * 6.4 + 12 < room;
        const text = fits(onset.label, Math.max(width - ox, ox)) ? onset.label : onset.label.split(",")[0]!, left = !fits(text, width - ox);
        return (
          <g>
            <line className="gm-p-onset" x1={ox} x2={ox} y1={top - 13} y2={y1} />
            <path className="gm-p-flag" d={`M${ox} ${top - 13}h${left ? -7 : 7}l${left ? 2.5 : -2.5} 4l${left ? -2.5 : 2.5} 4H${ox}Z`} />
            <text className="gm-p-mark gm-p-halo" x={ox + (left ? -11 : 11)} y={top - 4} textAnchor={left ? "end" : "start"}>{text}</text>
          </g>
        );
      })()}
      {ends.map((e) => (
        <g key={e.l.tone}>
          <circle className={`gm-p-f-${e.l.tone}`} cx={e.px} cy={e.py} r={3} />
          <text className="gm-p-mark gm-p-halo" x={e.px + 7} y={e.ty + 4}>{e.l.end}</text>
        </g>
      ))}
      {p.axis && (
        <g>
          <line className="gm-p-axis" x1={M.l} x2={width - M.r} y1={y1} y2={y1} />
          {xt.map((t) => <text key={t} className="gm-p-tick num" x={x(t)} y={y1 + 16} textAnchor="middle">{c.axis === "height" ? Math.round(t * 100) : num(t, xt.length > 1 && xt[1]! - xt[0]! < 0.5 ? 2 : xt.length > 1 && xt[1]! - xt[0]! < 1 ? 1 : 0)}</text>)}
          <text className="gm-p-tick" x={(M.l + width - M.r) / 2} y={h - 9} textAnchor="middle">{axisTitle(c)}</text>
        </g>
      )}
    </>
  );
});

export function Plot(p: PlotProps) {
  const { c, width, lines, unit, playhead, inspect } = p;
  const id = useId().replace(/:/g, "");
  const lane = p.onset ? 17 : 0, top = (p.regionLabels ? 20 : 8) + lane, plotH = p.height ?? 150, h = top + plotH + (p.axis ? 42 : 6);
  const g = c.grid, d = extent(lines.flatMap((l) => [l.v, l.lo ?? [], l.hi ?? []]), 0.08, [...(p.include ?? []), ...(p.noise ? [p.noise, -p.noise] : [])]);
  // Leave a strip under the lines for the sticking lanes.
  const y = linear([d[0] - (p.stick?.length ? (d[1] - d[0]) * 0.16 : 0), d[1]], [top + plotH, top]);
  const x = linear([g[0] ?? 0, g[g.length - 1] ?? 1], [M.l, width - M.r]);
  const root = useRef<HTMLDivElement>(null), head = useRef<SVGGElement>(null), look = useRef<SVGGElement>(null);
  const outs = useRef<(HTMLElement | null)[]>([]), where = useRef<HTMLElement>(null);
  const input = useAxisInput(c, playhead, inspect, (px) => clamp(x.invert(px), ...x.domain));

  usePaint(playhead, inspect, () => {
    const here = rawToAxis(c, c.subject.t, playhead.get().t), u = inspect.u ?? here;
    const place = (el: SVGGElement | null, at: number | null) => {
      if (!el) return;
      el.style.display = at == null ? "none" : "";
      if (at != null) el.setAttribute("transform", `translate(${x(at).toFixed(2)} 0)`);
    };
    place(head.current, here);
    place(look.current, inspect.u);
    const vals = lines.map((l) => (u == null ? null : valueAt(g, l.v, u)));
    if (u != null) lines.forEach((_, i) => {
      const dot = (inspect.u == null ? head : look).current?.children[i + 1] as SVGCircleElement | undefined, v = vals[i];
      if (dot) { dot.style.display = v == null ? "none" : ""; if (v != null) dot.setAttribute("cy", y(v).toFixed(2)); }
    });
    if (inspect.u != null) for (const el of Array.from(head.current?.children ?? []).slice(1)) (el as SVGElement).style.display = "none";
    const text = vals.map((v) => (v == null ? "\u2013" : num(v * unit.k, unit.digits, lines[0]?.tone === "diff")));
    const [a, b] = vals;
    if (p.readDiff) text.push(isNum(a) && isNum(b) ? num((a - b) * unit.k, unit.digits, true) : "\u2013");
    text.forEach((s, i) => { const el = outs.current[i]; if (el && el.textContent !== s) el.textContent = s; });
    if (where.current) where.current.textContent = u == null ? "" : axisWords(c, u);
    const el = root.current;
    if (el && u != null) {
      el.setAttribute("aria-valuenow", u.toFixed(3));
      el.setAttribute("aria-valuetext", `${axisWords(c, u)}: ${names.map((n, i) => `${n} ${text[i] === "\u2013" ? "not observed" : text[i]}`).join(", ")} ${unit.unit}`);
    }
  });

  const names = [...lines.map((l) => (l.tone === "now" ? "Now" : l.tone === "then" ? thenShort(c) : "Difference")), ...(p.readDiff ? ["Difference"] : [])];
  const { height: _h, playhead: _p, inspect: _i, title, note, readDiff: _r, ...rest } = p;
  return (
    <div className="gm-p-plot">
      <div className="gm-p-plot-head">
        <h4>{title}<small>{unit.unit}{note ? `, ${note}` : ""}</small></h4>
        <dl>{names.map((n, i) => (
          <div key={n}><dt>{n === "Difference" ? "Diff." : <><i className={`gm-p-sw gm-p-sw-${lines[i]?.tone}`} />{n}</>}</dt><dd className="num" ref={(el) => { outs.current[i] = el; }}>{"\u2013"}</dd></div>
        ))}</dl>
      </div>
      <div
        ref={root} className="gm-p-hit" tabIndex={0} role="slider" aria-label={`${title}, ${unit.unit}. ${KEYS}`}
        aria-valuemin={x.domain[0]} aria-valuemax={x.domain[1]} aria-valuenow={x.domain[0]} {...input}
      >
        <svg width={width} height={h} aria-hidden="true">
          <Static {...rest} top={top} h={h} plotH={plotH} y={y} id={id} />
          <g ref={look} className="gm-p-look"><line y1={top} y2={top + plotH} />{lines.map((l) => <circle key={l.tone} className={`gm-p-dot gm-p-f-${l.tone}`} r={4} />)}</g>
          <g ref={head} className="gm-p-head"><line y1={top} y2={top + plotH} />{lines.map((l) => <circle key={l.tone} className={`gm-p-dot gm-p-f-${l.tone}`} r={4} />)}</g>
        </svg>
      </div>
      <span ref={where} className="visually-hidden" />
    </div>
  );
}
