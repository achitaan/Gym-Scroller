import { useEffect, useRef, useState } from "react";
import { api, type ApiError } from "@/api/client";
import type { Attempt, Fork, Lift, MeetPlan, MeetRequest } from "@/contracts";
import { Button, ButtonLink, Link, MeasureText, Notice, NumberField, Page, Segmented, Sheet, Skeleton, useUnits } from "@/ui";
import { TotalHistogram } from "@/ui/charts/TotalHistogram";
import { Light, Plates, platesPerSide } from "@/ui/Plates";
import { useSession } from "@/ui/session";
import { formatNumber } from "@/ui/units";
import { chance, LIFT_NAME, LIFTS, PLUS_MINUS } from "@/ui/words";
import { Limits } from "./shared";

type Strategy = NonNullable<MeetRequest["strategy"]>;
type Overrides = Partial<Record<Lift, number[]>>;
type Reason = NonNullable<MeetRequest["miss_reasons"]>[string];
/** What happened so far on one lift: the opener that was missed, how many times, and why once the lifter has said so. */
interface Miss { openerKg: number; count: number; reason?: Reason }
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
          miss_reasons: Object.fromEntries(misses.flatMap(([l, m]) => (m.reason ? [[l, m.reason]] : []))),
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
  const technical = mode === "live" && lifts.some((l) => answered[l]?.reason === "technical");
  const out = mode === "live" ? lifts.find((l) => answered[l]?.count === 3) : undefined;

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
                forks={(plan.forks ?? []).filter((f) => f.lift === lift)} busy={busy} live={mode === "live"} edited={!!overrides[lift]}
                missed={mode === "live" ? answered[lift] : undefined} chosen={missed[lift]?.reason}
                onMissed={(m) => setMissed((all) => ({ ...all, [lift]: m }))}
                onReason={(reason) => setMissed((all) => (all[lift] ? { ...all, [lift]: { ...all[lift], reason } } : all))}
                onEdit={() => setEditing(lift)}
              />
            ))}
            {mode === "plan" && <p className="quiet attempts-note">Second and third are for when the attempt before is good. After a miss you take the same weight again. These are the chances before your first attempt. On the day they move with every result.</p>}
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
                <div><dt>Risk of bombing out</dt><dd className="big">{out ? <span className="small">It happened: three misses on the {LIFT_NAME[out].toLowerCase()}, no total</span> : <><span className="num">{chance(plan.p_bomb_out)}</span><span className="measure-note">Three misses on one lift, no total{technical && ". Does not count the same mistake again"}</span></>}</dd></div>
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
            <p className="quiet">{PLUS_MINUS}</p>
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
const REASONS: { value: Reason; label: string }[] = [{ value: "strength", label: "Too heavy" }, { value: "technical", label: "Depth, command or groove" }];
/** What the chance of the next attempt rests on. Until the lifter answers, the plan assumes the weight was too heavy. */
const RESTS_ON: Record<Reason | "unknown", (chance: string) => string> = {
  strength: (p) => `Your chance to make it is ${p}, now that this weight was too heavy once.`,
  technical: (p) => `Your chance to be strong enough is ${p}. We cannot say how likely the same mistake is.`,
  unknown: (p) => `If the weight was too heavy, your chance to make it is ${p}.`,
};

function LiftRow({ lift, attempts, forks, busy, live, missed, chosen, edited, onMissed, onReason, onEdit }: {
  lift: Lift; attempts: Attempt[]; forks: Fork[]; busy: boolean; live: boolean; missed?: Miss; chosen?: Reason; edited: boolean;
  onMissed: (m: Miss | undefined) => void; onReason: (r: Reason) => void; onEdit: () => void;
}) {
  const { weight } = useUnits();
  const next = attempts[0];
  const count = missed?.count ?? 0;
  const gone: Attempt[] = Array.from({ length: count }, (_, i) => ({ lift, number: (i + 1) as Attempt["number"], weight_kg: missed!.openerKg, p_make: 0 }));
  const upcoming = attempts.filter((a) => a.number > count);
  // On the day, what follows an attempt depends on it. The plan as a whole does not take sides.
  const path = live ? upcoming.map((a) => forks.find((f) => f.after === a.number - 1)?.if_made ?? a) : upcoming;
  const again = live ? forks[0]?.if_missed : undefined;
  return (
    <div className="lift-row">
      <div className="lift-row-head">
        <h2>{LIFT_NAME[lift]}</h2>
        {live
          ? <div className="row">
              {next && count < 3 && <Button size="sm" variant="danger" waiting={busy} onClick={() => onMissed({ ...missed, openerKg: missed?.openerKg ?? next.weight_kg, count: count + 1 })}>{count ? "Missed it again" : "I missed my opener"}</Button>}
              {missed && <Button size="sm" variant="quiet" onClick={() => onMissed(count > 1 ? { ...missed, count: count - 1 } : undefined)}>Undo</Button>}
            </div>
          : <Button size="sm" variant="quiet" waiting={busy} onClick={onEdit} aria-label={`Change ${LIFT_NAME[lift].toLowerCase()} attempts`}>{edited ? "Your numbers" : "Change"}</Button>}
      </div>
      {missed && upcoming[0] && (
        <div className="now">
          <p role="status">
            <strong>{upcoming[0].weight_kg === missed.openerKg ? `Take ${weight(missed.openerKg)} again.` : `Go to ${weight(upcoming[0].weight_kg)}.`}</strong> {RESTS_ON[missed.reason ?? "unknown"](chance(upcoming[0].p_make))} One good lift keeps you in the meet, so that comes before the total.
          </p>
          <div className="miss-why" role="group" aria-label={`Why you missed the ${LIFT_NAME[lift].toLowerCase()}`}>
            <p aria-hidden="true">Why did you miss?</p>
            {REASONS.map((r) => <button key={r.value} type="button" aria-pressed={chosen === r.value} onClick={() => onReason(r.value)}>{r.label}</button>)}
          </div>
        </div>
      )}
      {count === 3 && <p className="now" role="status"><strong>Three misses.</strong> There is no total today. Any lifts you still take count for themselves.</p>}
      <ol className="attempts">
        {gone.map((a) => <AttemptCell key={a.number} a={a} gone next={false} />)}
        {path.map((a) => <AttemptCell key={a.number} a={a} gone={false} next={live && a.number === count + 1} after={live && a.number > count + 1} />)}
      </ol>
      {again && <p className="quiet attempts-note">If you miss the {ORDINAL[(again.number - 1) as 1 | 2].toLowerCase()}, take {weight(again.weight_kg)} again: {chance(again.p_make)} {missed?.reason === "technical" ? "if the mistake does not come back" : "to make it if it was too heavy"}.</p>}
    </div>
  );
}

function AttemptCell({ a, gone, next, after }: { a: Attempt; gone: boolean; next: boolean; after?: boolean }) {
  const { weightNumber, weightUnit, system } = useUnits();
  const plates = platesPerSide(a.weight_kg, true);
  return (
    <li className={gone ? "gone" : next ? "next" : undefined}>
      <span className="ordinal">{ORDINAL[a.number]}{next && <span className="next-word"> next</span>}{gone && <Light result="miss" size={18} />}</span>
      <span className="num attempt-kg">{weightNumber(a.weight_kg)}<span className="visually-hidden"> {weightUnit}</span></span>
      {system === "imperial" && <span className="quiet">{formatNumber(a.weight_kg, 1)} kg</span>}
      {after && <span className="quiet">if you make the {ORDINAL[(a.number - 1) as 1 | 2].toLowerCase()}</span>}
      <div className="attempt-plates">{plates && <Plates kg={a.weight_kg} collars height={40} />}</div>
      {gone ? <span className="make">Missed</span> : (
        <span className="make"><i style={{ width: `${a.p_make * 100}%` }} /><span><strong>{chance(a.p_make)}</strong> make</span></span>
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
