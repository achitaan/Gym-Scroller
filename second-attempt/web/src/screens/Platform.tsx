import { useEffect, useRef, useState } from "react";
import { api, type ApiError } from "@/api/client";
import type { Attempt, Lift, MeetPlan, MeetRequest } from "@/contracts";
import { Button, ButtonLink, Link, MeasureText, Notice, NumberField, Page, Segmented, Sheet, Skeleton, useUnits } from "@/ui";
import { TotalHistogram } from "@/ui/charts/TotalHistogram";
import { Light, Plates, platesPerSide } from "@/ui/Plates";
import { useSession } from "@/ui/session";
import { formatNumber } from "@/ui/units";
import { LIFT_NAME, LIFTS, percent } from "@/ui/words";
import { Limits } from "./shared";

type Strategy = NonNullable<MeetRequest["strategy"]>;
type Overrides = Partial<Record<Lift, number[]>>;
/** What happened so far on one lift: the opener that was missed, and how many times that weight was missed. */
interface Miss { openerKg: number; count: number }
type Missed = Partial<Record<Lift, Miss>>;

const STRATEGY: Record<Strategy, string> = {
  safe: "Openers you can hit on a bad day, small jumps.",
  balanced: "A sure opener, a second that builds the total, a third worth trying.",
  aggressive: "Bigger jumps for a bigger ceiling. More misses.",
};

const clean = <T,>(o: Partial<Record<Lift, T>>) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as Record<string, T>;

export function PlatformScreen() {
  const { session } = useSession();
  const [strategy, setStrategy] = useState<Strategy>("balanced");
  const [overrides, setOverrides] = useState<Overrides>({});
  const [missed, setMissed] = useState<Missed>({});
  const [mode, setMode] = useState<"plan" | "live">("plan");
  const [about, setAbout] = useState<{ bodyweight: number | null; sex: "male" | "female" | null }>({ bodyweight: null, sex: null });
  const [plan, setPlan] = useState<MeetPlan | null>(null);
  /** The misses the plan on screen was worked out with. Advice must never pair a new miss with an old plan. */
  const [answered, setAnswered] = useState<Missed>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(true);
  const [editing, setEditing] = useState<Lift | null>(null);
  const [round, setRound] = useState(0);
  const latest = useRef(0);

  useEffect(() => {
    const ticket = ++latest.current;
    setBusy(true);
    const t = setTimeout(async () => {
      try {
        const misses = mode === "live" ? Object.entries(clean(missed)) : [];
        const p = await api.planMeet({
          strategy,
          // A missed opener is a fact: pin it and let everything after it be planned again.
          overrides_kg: { ...clean(overrides), ...Object.fromEntries(misses.map(([l, m]) => [l, [m.openerKg]])) },
          missed_openers: Object.fromEntries(misses.map(([l, m]) => [l, m.count])),
          bodyweight_kg: about.bodyweight, sex: about.sex,
        });
        if (latest.current === ticket) { setPlan(p); setAnswered(Object.fromEntries(misses)); setError(null); }
      } catch (e) {
        if (latest.current === ticket) setError(e as ApiError);
      } finally {
        if (latest.current === ticket) setBusy(false);
      }
    }, plan ? 250 : 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- plan is the output
  }, [strategy, overrides, missed, mode, about, round]);

  const lifts = plan ? LIFTS.filter((l) => plan.strength[l]) : [];
  const edited = Object.keys(clean(overrides)).length > 0;

  return (
    <Page title="Platform">
      <div className="platform-controls">
        <Segmented label="Mode" value={mode} onChange={setMode} options={[{ value: "plan", label: "Plan" }, { value: "live", label: "On the day" }]} />
        <div className="strategy">
          <Segmented label="Strategy" block value={strategy} onChange={setStrategy} options={[{ value: "safe", label: "Safe" }, { value: "balanced", label: "Balanced" }, { value: "aggressive", label: "Aggressive" }]} />
          <p className="quiet">{STRATEGY[strategy]}</p>
        </div>
      </div>

      {error && <Notice tone="error" title="The plan could not be worked out" actions={<Button size="sm" variant="secondary" onClick={() => setRound((r) => r + 1)}>Try again</Button>}>{error.message}</Notice>}
      {!plan && !error && <div className="stack" role="status" aria-label="Working out your attempts"><Skeleton height={90} /><Skeleton height={90} /><Skeleton height={90} /></div>}

      {plan && lifts.length === 0 && (
        <Notice title="No lift has enough logged sets for a plan" actions={<ButtonLink href="/" size="sm" variant="secondary">See your lifts</ButtonLink>}>
          Attempts come from your own estimated maxes. Log a few hard barbell sets of the squat, bench press or deadlift in Hevy, then sync.
        </Notice>
      )}

      {plan && lifts.length > 0 && (
        <div className={busy ? "platform is-busy" : "platform"} aria-busy={busy}>
          <section className="card3" aria-label="Attempts">
            {lifts.map((lift) => (
              <LiftRow
                key={lift} lift={lift} attempts={plan.attempts.filter((a) => a.lift === lift).sort((a, b) => a.number - b.number)}
                busy={busy} live={mode === "live"} missed={mode === "live" ? answered[lift] : undefined} edited={!!overrides[lift]}
                onMissed={(m) => setMissed((all) => ({ ...all, [lift]: m }))}
                onEdit={() => setEditing(lift)}
              />
            ))}
          </section>
          {plan.missing_lifts.length > 0 && (
            <Notice tone="warn" title={`No plan for ${plan.missing_lifts.map((l) => LIFT_NAME[l].toLowerCase()).join(" and ")}`}>
              There are not enough logged barbell sets to estimate {plan.missing_lifts.length > 1 ? "those lifts" : "that lift"}, so the total below leaves {plan.missing_lifts.length > 1 ? "them" : "it"} out.
            </Notice>
          )}
          <section className="total" aria-labelledby="total-h">
            <div>
              <h2 id="total-h">Total{plan.missing_lifts.length > 0 && ", lifts above only"}</h2>
              <TotalNumber plan={plan} />
              <dl className="readout">
                <div><dt>Risk of bombing out</dt><dd className="big"><span className="num">{percent(plan.p_bomb_out)}</span><span className="measure-note">Three misses on one lift, no total</span></dd></div>
                <div><dt>DOTS at the middle total</dt><dd className="big">{plan.dots_p50 != null ? <span className="num">{plan.dots_p50.toFixed(0)}</span> : <span className="muted small">Needs body weight and sex, below</span>}</dd></div>
              </dl>
            </div>
            <TotalHistogram plan={plan} />
          </section>
          <About value={about} onChange={setAbout} canReadLog={!!session.body_measurements_consent} />
          <section className="basis">
            <h2>What the plan is built on</h2>
            <dl className="readout">
              {Object.entries(plan.strength).map(([l, m]) => <div key={l}><dt>{LIFT_NAME[l as Lift]} max</dt><dd className="big"><MeasureText measure={m} /></dd></div>)}
            </dl>
            <Limits title="Assumptions" items={plan.assumptions} />
          </section>
          {edited && <Button variant="secondary" size="sm" onClick={() => setOverrides({})}>Go back to the suggested attempts</Button>}
        </div>
      )}
      {editing && plan && (
        <EditSheet
          lift={editing} current={plan.attempts.filter((a) => a.lift === editing).sort((a, b) => a.number - b.number).map((a) => a.weight_kg)} edited={!!overrides[editing]}
          onClose={() => setEditing(null)} onSave={(v) => { setOverrides((o) => ({ ...o, [editing]: v })); setEditing(null); }}
        />
      )}
    </Page>
  );
}

function TotalNumber({ plan }: { plan: MeetPlan }) {
  const { weightNumber, weightUnit, weight } = useUnits();
  return (
    <p className="total-num">
      <span className="num score">{weightNumber(plan.total_p50_kg)}<small>{weightUnit}</small></span>
      <span className="muted">{plan.total_p10_kg > 0 ? `Eight meets in ten land between ${weight(plan.total_p10_kg)} and ${weight(plan.total_p90_kg)}.` : `More than one meet in ten ends without a total. The best tenth reach ${weight(plan.total_p90_kg)}.`} Average {weight(plan.expected_total_kg)}, counting misses.</span>
    </p>
  );
}

const ORDINAL = { 1: "Opener", 2: "Second", 3: "Third" } as const;

function LiftRow({ lift, attempts, busy, live, missed, edited, onMissed, onEdit }: {
  lift: Lift; attempts: Attempt[]; busy: boolean; live: boolean; missed?: Miss; edited: boolean; onMissed: (m: Miss | undefined) => void; onEdit: () => void;
}) {
  const { weight } = useUnits();
  const next = attempts[0];
  const count = missed?.count ?? 0;
  const gone: Attempt[] = Array.from({ length: count }, (_, i) => ({ lift, number: (i + 1) as Attempt["number"], weight_kg: missed!.openerKg, p_make: 0 }));
  const upcoming = attempts.filter((a) => a.number > count);
  return (
    <div className="lift-row">
      <div className="lift-row-head">
        <h2>{LIFT_NAME[lift]}</h2>
        {live
          ? <div className="row">
              {next && count < 3 && <Button size="sm" variant="danger" waiting={busy} onClick={() => onMissed({ openerKg: missed?.openerKg ?? next.weight_kg, count: count + 1 })}>{count ? "Missed it again" : "I missed my opener"}</Button>}
              {missed && <Button size="sm" variant="quiet" onClick={() => onMissed(count > 1 ? { ...missed, count: count - 1 } : undefined)}>Undo</Button>}
            </div>
          : <Button size="sm" variant="quiet" waiting={busy} onClick={onEdit} aria-label={`Change ${LIFT_NAME[lift].toLowerCase()} attempts`}>{edited ? "Your numbers" : "Change"}</Button>}
      </div>
      {missed && upcoming[0] && (
        <p className="now" role="status">
          <strong>{upcoming[0].weight_kg === missed.openerKg ? `Take ${weight(missed.openerKg)} again.` : `Go to ${weight(upcoming[0].weight_kg)}.`}</strong> {percent(upcoming[0].p_make)} to make it, now that you have missed. One good lift keeps you in the meet, so that comes before the total.
        </p>
      )}
      {count === 3 && <p className="now" role="status"><strong>Three misses.</strong> There is no total today. Any lifts you still take count for themselves.</p>}
      <ol className="attempts">
        {gone.map((a) => <AttemptCell key={a.number} a={a} gone next={false} />)}
        {upcoming.map((a) => <AttemptCell key={a.number} a={a} gone={false} next={live && a.number === count + 1} />)}
      </ol>
    </div>
  );
}

function AttemptCell({ a, gone, next }: { a: Attempt; gone: boolean; next: boolean }) {
  const { weightNumber, weightUnit, system } = useUnits();
  const plates = platesPerSide(a.weight_kg, true);
  return (
    <li className={gone ? "gone" : next ? "next" : undefined}>
      <span className="ordinal">{ORDINAL[a.number]}{next && <span className="next-word"> next</span>}{gone && <Light result="miss" size={18} />}</span>
      <span className="num attempt-kg">{weightNumber(a.weight_kg)}<span className="visually-hidden"> {weightUnit}</span></span>
      {system === "imperial" && <span className="quiet">{formatNumber(a.weight_kg, 1)} kg</span>}
      <div className="attempt-plates">{plates && <Plates kg={a.weight_kg} collars height={40} />}</div>
      {gone ? <span className="make">Missed</span> : (
        <span className="make"><i style={{ width: `${a.p_make * 100}%` }} /><span><strong>{percent(a.p_make)}</strong> make</span></span>
      )}
    </li>
  );
}

function EditSheet({ lift, current, edited, onClose, onSave }: { lift: Lift; current: number[]; edited: boolean; onClose: () => void; onSave: (v: number[] | undefined) => void }) {
  const [vals, setVals] = useState<(number | null)[]>(current);
  const ok = vals.every((v): v is number => v != null && v > 0);
  const rising = ok && vals.every((v, i) => i === 0 || v >= vals[i - 1]!);
  return (
    <Sheet open onClose={onClose} title={`${LIFT_NAME[lift]} attempts`}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); if (rising) onSave(vals as number[]); }}>
        <p className="muted">Type the numbers you have in mind to see how likely they are. Meets are loaded in kilograms.</p>
        <div className="edit3">
          {([1, 2, 3] as const).map((n, i) => (
            <NumberField key={n} label={ORDINAL[n]} unit="kg" min={20} max={600} value={vals[i] ?? null} onChange={(v) => setVals((xs) => xs.map((x, j) => (j === i ? v : x)))} />
          ))}
        </div>
        {ok && !rising && <p className="quiet" role="alert">The bar never goes down in a meet. Each attempt has to be at least the one before.</p>}
        <Button type="submit" block disabled={!rising}>Work out these attempts</Button>
        {edited && <Button block variant="quiet" onClick={() => onSave(undefined)}>Use the suggested attempts</Button>}
      </form>
    </Sheet>
  );
}

function About({ value, onChange, canReadLog }: { value: { bodyweight: number | null; sex: "male" | "female" | null }; onChange: (v: typeof value) => void; canReadLog: boolean }) {
  const { toKg, toDisplay, weightUnit } = useUnits();
  return (
    <details className="why">
      <summary><span>Add body weight for a DOTS score</span></summary>
      <div className="about">
        <NumberField label="Body weight" unit={weightUnit} min={weightUnit === "lb" ? 66 : 30} max={weightUnit === "lb" ? 550 : 250} value={value.bodyweight == null ? null : Math.round(toDisplay(value.bodyweight) * 10) / 10} onChange={(v) => onChange({ ...value, bodyweight: v == null ? null : toKg(v) })} />
        <div className="field"><span className="field-label">Formula</span>
          <Segmented label="DOTS formula" value={value.sex ?? "none"} onChange={(v) => onChange({ ...value, sex: v === "none" ? null : v })} options={[{ value: "none", label: "Off" }, { value: "male", label: "Men" }, { value: "female", label: "Women" }]} />
        </div>
      </div>
      <p className="quiet">Used for this calculation and not stored.{canReadLog && " If you leave body weight empty, your latest Hevy entry is used."} <Link href="/privacy">Privacy</Link></p>
    </details>
  );
}
