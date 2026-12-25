import { useState } from "react";
import { api } from "@/api/client";
import { invalidate, useAction } from "@/api/resource";
import type { Call, CallBoard, Lift } from "@/contracts";
import { Button, Notice, NumberField, Segmented, useUnits } from "@/ui";
import { shortDate } from "@/ui/dates";
import { LIFT_NAME, LIFTS, plural } from "@/ui/words";
import { firstLift } from "./words";

const MAX_KG = 600, MAX_REPS = 20;

/** Starts from the last top set in the log, never from anything heavier. */
export function NewCall({ board, onMade }: { board: CallBoard; onMade: (call: Call) => void }) {
  const { weight, toDisplay, toKg, weightUnit } = useUnits();
  const recent = (lift: Lift) => board.recent_sets.filter((s) => s.lift === lift);
  const [lift, setLift] = useState<Lift>(() => firstLift(board, new URLSearchParams(location.search).get("lift")));
  const [kg, setKg] = useState<number | null>(() => recent(lift)[0]?.weight_kg ?? null);
  const [reps, setReps] = useState<number | null>(() => recent(lift)[0]?.reps ?? null);
  const make = useAction(async () => {
    const call = await api.makeCall({ lift, weight_kg: kg!, reps: reps! });
    onMade(call);
    invalidate("calls");
  });
  const choose = (next: Lift) => {
    setLift(next);
    setKg(recent(next)[0]?.weight_kg ?? null);
    setReps(recent(next)[0]?.reps ?? null);
  };
  const shown = kg == null ? null : Math.round(toDisplay(kg) * 100) / 100;
  const whole = reps != null && Number.isInteger(reps);
  return (
    <form className="call-new stack" onSubmit={(e) => { e.preventDefault(); if (kg && whole && !make.busy) void make.run(); }}>
      <Segmented label="Lift" block value={lift} onChange={choose} options={LIFTS.map((l) => ({ value: l, label: l === "bench" ? "Bench" : LIFT_NAME[l] }))} />
      {board.no_number[lift] && <Notice>{board.no_number[lift]} You and your own AI still can.</Notice>}
      <div className="call-fields">
        <NumberField label="Weight" unit={weightUnit} min={1} max={Math.floor(toDisplay(MAX_KG))} value={shown} onChange={(v) => setKg(v == null ? null : toKg(v))} />
        <NumberField label="Reps" min={1} max={MAX_REPS} value={reps} onChange={setReps} error={reps != null && !whole ? "Enter whole reps." : undefined} />
      </div>
      {recent(lift).length > 0 && (
        <div className="call-recent">
          <p className="quiet" id="recent-h">Your latest top sets</p>
          <ul aria-labelledby="recent-h">
            {recent(lift).map((s) => (
              <li key={`${s.weight_kg}x${s.reps}`}>
                <button type="button" aria-pressed={kg === s.weight_kg && reps === s.reps} onClick={() => { setKg(s.weight_kg); setReps(s.reps); }}>
                  {weight(s.weight_kg)} × {s.reps}<span className="quiet">{shortDate(s.day)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {make.error && <Notice tone="error">{make.error.message}</Notice>}
      <div><Button type="submit" busy={make.busy} disabled={!kg || !whole}>Call this set</Button></div>
      <p className="quiet">Call a set you were going to do anyway, before you start the workout in Hevy. Hevy stores when a workout began, not when you did a set, so a later call cannot count. A call stays open for {plural(board.days_to_settle, "day")}, and changing your plan costs nothing.</p>
    </form>
  );
}
