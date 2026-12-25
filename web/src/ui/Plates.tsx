/** The load as it goes on the sleeve: competition plate colours are the one place strong colour is used. */
const PLATES = [
  { kg: 25, h: 1, w: 9, fill: "var(--plate-25)" },
  { kg: 20, h: 1, w: 8, fill: "var(--plate-20)" },
  { kg: 15, h: 0.89, w: 7, fill: "var(--plate-15)" },
  { kg: 10, h: 0.72, w: 7, fill: "var(--plate-10)" },
  { kg: 5, h: 0.51, w: 6, fill: "var(--plate-5)" },
  { kg: 2.5, h: 0.42, w: 5, fill: "var(--plate-small)" },
  { kg: 1.25, h: 0.35, w: 4, fill: "var(--plate-small)" },
];
const BAR_KG = 20;
const COLLAR_KG = 2.5;

export function platesPerSide(totalKg: number, collars: boolean): number[] | null {
  let side = (totalKg - BAR_KG) / 2 - (collars ? COLLAR_KG : 0);
  if (side < 0) return null;
  const out: number[] = [];
  for (const p of PLATES) while (side >= p.kg - 1e-6) { out.push(p.kg); side -= p.kg; }
  return out;
}

export function Plates({ kg, collars = false, height = 44 }: { kg: number; collars?: boolean; height?: number }) {
  const plates = platesPerSide(kg, collars);
  if (!plates) return null;
  const mid = height / 2;
  let x = 10;
  const drawn = plates.map((k) => {
    const p = PLATES.find((q) => q.kg === k)!;
    const h = p.h * (height - 2);
    const r = <rect key={x} x={x + 0.5} y={mid - h / 2} width={p.w} height={h} rx="1.500" fill={p.fill} stroke="var(--plate-edge)" strokeWidth="1" />;
    x += p.w + 1;
    return r;
  });
  const end = x + (collars ? 8 : 0) + 10;
  return (
    <svg className="plates" viewBox={`0 0 ${end} ${height}`} role="img" aria-label={`Each side: ${plates.length ? plates.join(", ") : "empty"}${collars ? ", collar" : ""}`}>
      <rect x="0" y={mid - 2.5} width={end} height="5" fill="var(--rule-strong)" />
      <rect x="6" y={mid - 6} width="4" height="12" fill="var(--rule-strong)" />
      {drawn}
      {collars && <rect x={x + 1} y={mid - 6} width="7" height="12" rx="1" fill="var(--ink-3)" />}
    </svg>
  );
}

/** Referee light. White is a make, red is a miss; the shape inside says it without colour. */
export function Light({ result, size = 22 }: { result: "make" | "miss" | "open"; size?: number }) {
  const label = { make: "Made", miss: "Missed", open: "Not taken" }[result];
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label={label}>
      <circle cx="12" cy="12" r="10" fill={result === "miss" ? "var(--miss)" : result === "make" ? "var(--make-fill)" : "none"} stroke={result === "miss" ? "var(--miss)" : result === "make" ? "var(--ink)" : "var(--rule-strong)"} strokeWidth="2" strokeDasharray={result === "open" ? "3 3" : undefined} />
      {result === "miss" && <path d="M8 8l8 8M16 8l-8 8" stroke="var(--bg)" strokeWidth="2.600" />}
      {result === "make" && <path d="M7.500 12.500l3 3 6-7" stroke="#121413" strokeWidth="2.400" fill="none" />}
    </svg>
  );
}
