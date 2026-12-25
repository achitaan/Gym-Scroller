/**
 * A stroboscope drawing: one plate outline every 0.1 s, so crowding means the bar slowed.
 * The two speed profiles are drawn by hand to explain the idea. The caption says so.
 */
const W = 620, H = 560;
const FLOOR = 470, TOP = 92, R = 58;

function frames(speed: (h: number) => number, until: number): number[] {
  const out: number[] = [0];
  let h = 0;
  for (let i = 1; i < 1200 && h < until; i++) {
    h += speed(h) * 0.01;
    if (i % 10 === 0) out.push(Math.min(h, 1));
  }
  return out;
}
const dip = (depth: number) => (h: number) => {
  const rise = Math.min(1, 0.32 + h * 5.5);
  const stall = 1 - depth * Math.exp(-(((h - 0.47) / 0.12) ** 2));
  const lockout = h > 0.86 ? Math.max(0.3, 1 - (h - 0.86) * 4.5) : 1;
  return 0.86 * rise * stall * lockout;
};
const missed = frames(dip(0.97), 0.5).slice(0, 13);
const made = frames(dip(0.55), 0.995);

const yAt = (h: number) => FLOOR - R - h * (FLOOR - R - TOP);
const drift = (h: number, amount: number) => amount * Math.sin(Math.PI * Math.min(1, h)) - 6 * h;

export function StrobeIllustration() {
  const left = 168, right = 452;
  const stick = yAt(0.47);
  return (
    <figure className="strobe">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Illustration of two attempts. On the first, plate outlines crowd together below halfway and the bar stops. On the second, it slows at the same height and carries on to lockout.">
        <line x1="0" x2={W} y1={FLOOR} y2={FLOOR} stroke="var(--ink)" strokeWidth="3" />
        <line x1="24" x2={W - 24} y1={stick} y2={stick} stroke="var(--ink-3)" strokeDasharray="4 5" />
        <Attempt x={left} hs={missed} amount={26} last="var(--miss)" />
        <Attempt x={right} hs={made} amount={10} last="var(--ink)" />
        <text x={W / 2 + 6} textAnchor="middle" className="halo strobe-note"><tspan x={W / 2 + 6} y={stick - 8}>The bar</tspan><tspan x={W / 2 + 6} y={stick + 20}>slows here</tspan></text>
        <g transform={`translate(${left - 56} ${FLOOR + 46})`}>
          <circle r="11" cy="-6" fill="var(--miss)" /><path d="M-4.500 -10.500l9 9m0 -9l-9 9" stroke="var(--bg)" strokeWidth="2.600" />
          <text x="22" className="strobe-label">Attempt 1</text>
        </g>
        <g transform={`translate(${right - 56} ${FLOOR + 46})`}>
          <circle r="10" cy="-6" fill="var(--make-fill)" stroke="var(--ink)" strokeWidth="2" /><path d="M-4.500 -5.500l3 3 6 -7" stroke="#121413" strokeWidth="2.400" fill="none" />
          <text x="22" className="strobe-label">Attempt 2</text>
        </g>
      </svg>
      <figcaption>Illustration, not measured data. One plate outline every tenth of a second: the closer they sit, the slower the bar.</figcaption>
    </figure>
  );
}

function Attempt({ x, hs, amount, last }: { x: number; hs: number[]; amount: number; last: string }) {
  const pts = hs.map((h) => [x + drift(h, amount), yAt(h)] as const);
  const [ex, ey] = pts.at(-1)!;
  return (
    <g>
      {pts.map(([cx, cy], i) => (
        <circle key={i} className="strobe-plate" style={{ animationDelay: `${i * 0.1}s` }} cx={cx} cy={cy} r={R} fill="none" stroke="var(--ink)" strokeWidth="1.400" opacity={0.28 + (0.4 * i) / pts.length} />
      ))}
      <path d={pts.map(([cx, cy], i) => `${i ? "L" : "M"}${cx.toFixed(1)} ${cy.toFixed(1)}`).join("")} fill="none" stroke="var(--ink)" strokeWidth="2.500" />
      {pts.map(([cx, cy], i) => <circle key={i} cx={cx} cy={cy} r="3.500" fill="var(--ink)" />)}
      <circle cx={ex} cy={ey} r={R} fill="none" stroke={last} strokeWidth="5" />
      <circle cx={ex} cy={ey} r="9" fill={last} stroke="var(--bg)" strokeWidth="2" />
    </g>
  );
}
