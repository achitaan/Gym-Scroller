import { type KeyboardEvent, memo, type PointerEvent, useId, useMemo, useRef, useState } from "react";
import { Segmented, useUnits } from "@/ui";
import type { PanelProps } from "../boundary";
import type { Comparison, GhostRep } from "../contracts.gen";
import { mapTime } from "../timemap";
import { rep, seekIndex, stickingOnAxis } from "./axis";
import { bandColor, type Theme } from "./color";
import { clamp, extent, isNum, linear, linePath, locate, type Nums, sampleAt, ticks } from "./scale";
import { Inspect, Key, KEYS, thenShort, UnitNote, usePaint, useTheme, useWidth } from "./shared";
import { deltaWords, num, shownUnit, zBin } from "./words";

type Mode = "rep" | "speed" | "diff";
interface Path { tone: "now" | "then"; t: Nums; x: Nums; y: Nums; v: Nums; name: string; rep?: GhostRep }
const DOT_S = 0.1, PAD = { l: 44, r: 16, t: 26, b: 40 };

/** Height scale of a rep: y at 100 %, from any observed grid point. */
const fullHeight = (c: Comparison) => {
  const k = c.subject.y.findLastIndex((y, i) => isNum(y) && c.grid[i]! > 0.05);
  return k < 0 ? 1 : c.subject.y[k]! / c.grid[k]!;
};

/** Lift part of the rep; the lowering is drawn as a thin line without time dots. */
const lifting = (p: Path, t: number) => !p.rep || (t >= p.rep.concentric.start_s - 1e-3 && t <= p.rep.concentric.end_s + 1e-3);

const dots = (p: Path) => {
  const con = p.rep?.concentric, seen = p.t.filter((t): t is number => isNum(t) && lifting(p, t)), t0 = con?.start_s ?? seen[0] ?? 0;
  if (!seen.length) return [];
  const lo = Math.min(...seen), hi = Math.max(...seen), out: { x: number; y: number }[] = [];
  for (let k = Math.ceil((lo - t0) / DOT_S); t0 + k * DOT_S <= hi; k++) {
    const x = sampleAt(p.t, p.x, t0 + k * DOT_S), y = sampleAt(p.t, p.y, t0 + k * DOT_S);
    if (x != null && y != null) out.push({ x, y });
  }
  return out;
};

type S = ReturnType<typeof linear>;
const Mark = memo(function Mark({ p, sx, sy, c, mode, range, theme, z }: { p: Path; sx: S; sy: S; c: Comparison; mode: Mode; range: [number, number]; theme: Theme; z: Nums | undefined }) {
  const part = (up: boolean) => p.y.map((y, i) => { const t = p.t[i]; return isNum(y) && isNum(t) && lifting(p, t) === up ? y : null; });
  const segs = [];
  if (mode === "speed" || (mode === "diff" && p.tone === "now")) for (let i = 1; i < p.x.length; i++) {
    const [x0, y0, x1, y1, v] = [p.x[i - 1], p.y[i - 1], p.x[i], p.y[i], p.v[i]];
    if (!isNum(x0) || !isNum(y0) || !isNum(x1) || !isNum(y1) || !isNum(p.t[i - 1]) || !lifting(p, p.t[i - 1]!)) continue;
    const bin = zBin(z?.[i], -1);
    segs.push(<line key={i} x1={sx(x0)} y1={sy(y0)} x2={sx(x1)} y2={sy(y1)} className={mode === "diff" ? `gm-p-pathseg gm-p-z gm-p-z${bin == null ? "x" : bin}` : "gm-p-pathseg"}
      style={mode === "speed" ? { stroke: isNum(v) ? bandColor(Math.abs(v), ...range, theme) : "var(--rule-strong)" } : undefined} />);
  }
  const st = p.rep?.sticking, su = stickingOnAxis(c, p.t, p.rep);
  const inside = su && c.grid.map((u, i) => (u >= su.u0 && u <= su.u1 ? p.y[i] ?? null : null));
  return (
    <g>
      {st && inside && <path className={`gm-p-under gm-p-s-${p.tone}`} d={linePath(p.x, inside, sx, sy)} />}
      <path className={`gm-p-line gm-p-lower gm-p-s-${p.tone}`} d={linePath(p.x, part(false), sx, sy)} />
      {segs.length ? segs : <path className={`gm-p-line gm-p-s-${p.tone}`} d={linePath(p.x, part(true), sx, sy)} />}
      {dots(p).map((d, i) => <circle key={i} className={`gm-p-tdot gm-p-st-${p.tone}`} cx={sx(d.x)} cy={sy(d.y)} r={2.6} />)}
    </g>
  );
});

function Side({ c, paths, width, height, k, mode, playhead, inspect, range, theme, title, dx }: {
  c: Comparison; paths: Path[]; width: number; height: number; k: number; mode: Mode; playhead: PanelProps["playhead"]; inspect: Inspect;
  range: [number, number]; theme: Theme; title?: string; dx: [number, number, number, number];
}) {
  const { system } = useUnits(), u = shownUnit(c.unit, "length", system), su = shownUnit(c.unit, "speed", system), id = useId().replace(/:/g, "");
  const [x0, x1, y0, y1] = dx;
  const ph = height - PAD.t - PAD.b, pw = width - PAD.l - PAD.r;
  const ppu = Math.min(ph / (y1 - y0), pw / ((x1 - x0) * k)), mid = (x0 + x1) / 2, cx = PAD.l + pw / 2;
  const sx = useMemo(() => linear([mid - pw / 2 / (ppu * k), mid + pw / 2 / (ppu * k)], [PAD.l, width - PAD.r]), [mid, pw, ppu, k, width]);
  const sy = useMemo(() => linear([y0, y0 + ph / ppu], [height - PAD.b, PAD.t]), [y0, ph, ppu, height]);
  const now = useRef<SVGCircleElement>(null), then = useRef<SVGCircleElement>(null), look = useRef<SVGGElement>(null), tip = useRef<HTMLDivElement>(null), root = useRef<HTMLDivElement>(null);
  const near = useRef<"now" | "then">(paths[0]?.tone ?? "now");
  const vel = c.channels.find((q) => q.name === "velocity"), z = vel?.z;
  const map = c.maps[0], b = c.band, H = b ? fullHeight(c) : 1;

  const at = (e: PointerEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
    let best = 0, d = Infinity;
    for (const p of paths) for (let i = 0; i < p.x.length; i++) {
      const x = p.x[i], y = p.y[i];
      if (!isNum(x) || !isNum(y)) continue;
      const q = (sx(x) - px) ** 2 + (sy(y) - py) ** 2;
      if (q < d) { d = q; best = i; near.current = p.tone; }
    }
    return best;
  };
  const seek = (i: number) => { const t = seekIndex(c, c.subject, i); if (t != null) playhead.seek(t); };
  const nowIndex = () => Math.round(locate(c.subject.t, playhead.get().t) ?? 0);

  usePaint(playhead, inspect, () => {
    const t = playhead.get().t;
    const put = (el: SVGElement | null, p: Path | undefined, raw: number | null) => {
      const x = p && raw != null ? sampleAt(p.t, p.x, raw) : null, y = p && raw != null ? sampleAt(p.t, p.y, raw) : null;
      if (!el) return;
      el.style.display = x == null || y == null ? "none" : "";
      if (x != null && y != null) el.setAttribute("transform", `translate(${sx(x).toFixed(2)} ${sy(y).toFixed(2)})`);
    };
    put(now.current, paths.find((p) => p.tone === "now"), t);
    const m = map && !b ? mapTime(map, t) : null;
    put(then.current, paths.find((p) => p.tone === "then"), m && !m.held ? m.t : null);
    const i = inspect.u, p = paths.find((q) => q.tone === near.current) ?? paths[0], g = look.current, tp = tip.current;
    const x = i == null ? null : p?.x[i], y = i == null ? null : p?.y[i], v = i == null ? null : p?.v[i];
    const on = i != null && isNum(x) && isNum(y);
    if (g) { g.style.display = on ? "" : "none"; if (on) g.setAttribute("transform", `translate(${sx(x)} ${sy(y)})`); }
    if (tp) {
      tp.hidden = !on;
      if (on) {
        const d = vel?.delta[i];
        tp.textContent = `${p?.name}: ${num(y * u.k, u.digits)} ${u.unit} up, ${num(Math.abs(x) * u.k, u.digits)} ${u.unit} ${x < 0 ? "left" : "right"} of the start` +
          (isNum(v) ? `, ${num(Math.abs(v), su.digits)} ${su.unit}` : "") + (isNum(d) ? `. Now is ${deltaWords("velocity", d, c.unit, system)} here.` : ".");
        const left = sx(x) > width / 2;
        tp.style.left = left ? "" : `${Math.max(4, sx(x) + 14)}px`;
        tp.style.right = left ? `${Math.max(4, width - sx(x) + 14)}px` : "";
        tp.style.top = `${clamp(sy(y) - 24, 4, height - 110)}px`;
        root.current?.setAttribute("aria-valuetext", tp.textContent);
        root.current?.setAttribute("aria-valuenow", String(i));
      }
    }
  });

  const onset = c.earliest, ox = onset ? c.subject.x[onset.k] : null, oy = onset ? c.subject.y[onset.k] : null;
  const xt = ticks(sx.domain[0] * u.k, sx.domain[1] * u.k, Math.max(2, Math.floor(pw / 80))), yt = ticks(sy.domain[0] * u.k, sy.domain[1] * u.k, 6);
  const n = c.grid.length - 1;
  return (
    <div className="gm-p-side">
      <div
        ref={root} className="gm-p-hit" style={{ touchAction: "pan-y" }} tabIndex={0} role="slider" aria-label={`Bar path from the side${title ? `, ${title}` : ""}. ${KEYS}`}
        aria-valuemin={0} aria-valuemax={n} aria-valuenow={0}
        onPointerDown={(e) => { if (e.button) return; e.currentTarget.setPointerCapture(e.pointerId); const i = at(e); inspect.set(i); seek(i); }}
        onPointerMove={(e) => { const i = at(e); inspect.set(i); if (e.currentTarget.hasPointerCapture(e.pointerId)) seek(i); }}
        onPointerLeave={() => inspect.set(null)} onBlur={() => inspect.set(null)}
        onKeyDown={(e: KeyboardEvent) => {
          const i = inspect.u ?? nowIndex(), s = e.shiftKey ? 10 : 1;
          if (e.key === "ArrowUp" || e.key === "ArrowRight") inspect.set(clamp(i + s, 0, n));
          else if (e.key === "ArrowDown" || e.key === "ArrowLeft") inspect.set(clamp(i - s, 0, n));
          else if (e.key === "Enter" || e.key === " ") seek(i);
          else if (e.key === "Escape") inspect.set(null);
          else return;
          e.preventDefault(); e.stopPropagation();
        }}
      >
        <svg width={width} height={height} aria-hidden="true">
          {yt.map((t) => <g key={t}><line className={t === 0 ? "gm-p-zero" : "gm-p-grid"} x1={PAD.l} x2={width - PAD.r} y1={sy(t / u.k)} y2={sy(t / u.k)} /><text className="gm-p-tick num" x={PAD.l - 7} y={sy(t / u.k) + 4} textAnchor="end">{num(t, u.digits === 2 ? 1 : 0)}</text></g>)}
          {xt.map((t) => <g key={t}><line className={t === 0 ? "gm-p-zero" : "gm-p-grid"} x1={sx(t / u.k)} x2={sx(t / u.k)} y1={PAD.t} y2={height - PAD.b} /><text className="gm-p-tick num" x={sx(t / u.k)} y={height - PAD.b + 16} textAnchor="middle">{num(t, u.digits === 2 && xt[1]! - xt[0]! < 0.1 ? 2 : u.digits === 2 || xt[1]! - xt[0]! < 1 ? 1 : 0)}</text></g>)}
          <text className="gm-p-tick" x={PAD.l} y={14}>{title ? `${title}: height, ${u.unit}` : `Height, ${u.unit}`}</text>
          <text className="gm-p-tick" x={cx} y={height - 4} textAnchor="middle">{width < 260 ? "Horiz." : "Horizontal"}, {u.unit}{k > 1 ? (width < 260 ? `, ${k}x` : ` (stretched ${k}x)`) : ""}</text>
          {b && paths.length > 1 && <path className="gm-p-ribbon gm-p-f-then" d={bandD(c, H, sx, sy)} />}
          {[...paths].reverse().map((p) => <Mark key={p.tone} p={p} sx={sx} sy={sy} c={c} mode={mode} range={range} theme={theme} z={z} />)}
          {isNum(ox) && isNum(oy) && paths[0]?.tone === "now" && (
            <g><line className="gm-p-onset" x1={sx(ox) - 9} x2={sx(ox) + 9} y1={sy(oy)} y2={sy(oy)} />
              <text className="gm-p-mark gm-p-halo" x={sx(ox) - 14} y={sy(oy) + 4} textAnchor="end">Departs</text></g>
          )}
          {!title && paths.map((p, i) => {
            const e = p.x.findLastIndex((v, j) => isNum(v) && isNum(p.y[j]));
            const o = paths[1 - i], oe = o ? o.x.findLastIndex(isNum) : -1, right = !o || oe < 0 || p.x[e]! > o.x[oe]! || (p.x[e]! === o.x[oe]! && i === 0);
            return e < 0 ? null : <text key={p.tone} className="gm-p-mark gm-p-halo" x={sx(p.x[e]!) + (right ? 8 : -8)} y={sy(p.y[e]!) - 6} textAnchor={right ? "start" : "end"}>{p.name}</text>;
          })}
          <circle ref={then} className="gm-p-dot gm-p-f-then" r={6} /><circle ref={now} className="gm-p-dot gm-p-f-now" r={6} />
          <g ref={look} className="gm-p-look"><circle className="gm-p-ring" r={8} /></g>
        </svg>
      </div>
      <div ref={tip} className="gm-p-tip" id={id} hidden />
    </div>
  );
}

/** Interval of the reference band in x at each height. */
function bandD(c: Comparison, H: number, sx: S, sy: S) {
  const b = c.band!, up: string[] = [], down: string[] = [];
  c.grid.forEach((g, i) => { const lo = b.x_lo[i], hi = b.x_hi[i]; if (isNum(lo) && isNum(hi)) { up.push(`${sx(hi)} ${sy(g * H)}`); down.unshift(`${sx(lo)} ${sy(g * H)}`); } });
  return up.length ? `M${[...up, ...down].join("L")}Z` : "";
}

export function BarPaths({ comparison: c, analyses, playhead }: PanelProps) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [mode, setMode] = useState<Mode>("rep");
  const [k, setK] = useState<"1" | "3">("1");
  const inspect = useMemo(() => new Inspect(), []);
  const theme = useTheme(), { system } = useUnits(), su = shownUnit(c.unit, "speed", system);
  const { paths, box, range } = useMemo(() => {
    const s = c.subject, r = c.references[0], b = c.band, H = b ? fullHeight(c) : 1;
    const paths: Path[] = [{ tone: "now", ...s, name: "Now", rep: rep(analyses, s.ref) }];
    if (b) paths.push({ tone: "then", t: b.t_med, x: b.x_med, y: c.grid.map((g, i) => (isNum(b.x_med[i]) ? g * H : null)), v: b.v_med, name: "Usual" });
    else if (r) paths.push({ tone: "then", ...r, name: thenShort(c), rep: rep(analyses, r.ref) });
    const [x0, x1] = extent([...paths.map((p) => p.x), ...(b ? [b.x_lo, b.x_hi] : [])], 0.05), [y0, y1] = extent(paths.map((p) => p.y), 0.03);
    const speeds = paths.flatMap((p) => p.v.filter(isNum).map(Math.abs));
    return { paths, box: [x0, x1, y0, y1] as [number, number, number, number], range: [Math.min(...speeds, 0), Math.max(...speeds, 0.01)] as [number, number] };
  }, [c, analyses]);
  const split = mode === "speed" && paths.length > 1, w = split ? Math.min(420, Math.floor((width - 16) / 2)) : Math.min(560, width), h = width < 500 ? 420 : 500;
  const common = { c, height: h, k: Number(k), mode, playhead, inspect, range, theme, dx: box };
  return (
    <div className="gm-p">
      <div className="gm-p-bar">
        <Segmented label="Colour" value={mode} onChange={setMode} options={[{ value: "rep", label: "Rep" }, { value: "speed", label: "Speed" }, ...(c.channels.some((q) => q.name === "velocity") ? [{ value: "diff" as const, label: "Difference" }] : [])]} />
        <Segmented label="Horizontal stretch" value={k} onChange={setK} options={[{ value: "1", label: "1x" }, { value: "3", label: "3x wide" }]} />
      </div>
      <Key c={c} band />
      <div ref={ref} className="gm-p-sides">
        {width > 0 && (split ? paths.map((p) => <Side key={p.tone} {...common} paths={[p]} width={w} title={p.name} />) : <Side {...common} paths={paths} width={w} />)}
      </div>
      {mode === "speed" && <SpeedBar range={range} theme={theme} unit={su.unit} digits={su.digits} />}
      {mode === "diff" && <ZLegend less="Slower than then" more="Faster than then" />}
      <p className="gm-p-foot">Dots are {DOT_S} s apart: close together is slow. {c.band ? "" : "The wide underlay is the sticking region, the thin line the lowering. "}{k === "3" ? "Horizontal movement is stretched 3x; heights are true." : "Horizontal and vertical share one scale."}</p>
      <UnitNote c={c} />
    </div>
  );
}

function SpeedBar({ range, theme, unit, digits }: { range: [number, number]; theme: Theme; unit: string; digits: number }) {
  const stops = [0, 0.25, 0.5, 0.75, 1].map((k) => bandColor(k, 0, 1, theme)).join(",");
  return (
    <div className="gm-p-scale"><span>Slow <b className="num">{num(range[0], digits)}</b></span><i style={{ background: `linear-gradient(90deg, ${stops})` }} /><span><b className="num">{num(range[1], digits)}</b> {unit} fast</span></div>
  );
}

export function ZLegend({ less, more, missing }: { less: string; more: string; missing?: boolean }) {
  return (
    <div className="gm-p-scale">
      <span>{less}</span>
      <span className="gm-p-bins">{[-3, -2, -1, 0, 1, 2, 3].map((b) => <i key={b} className={`gm-p-zb gm-p-z${b}`}><small className="num">{["5x+", "3x", "2x", "noise", "2x", "3x", "5x+"][b + 3]}</small></i>)}</span>
      <span>{more}</span>
      {missing && <span className="gm-p-missing"><svg width="22" height="14" aria-hidden="true"><rect width="22" height="14" className="gm-p-nohatch" /><path d="M-2 14L12 0M4 18L20 0M12 18L28 0" className="gm-p-hatch" /></svg>Not observed</span>}
    </div>
  );
}
