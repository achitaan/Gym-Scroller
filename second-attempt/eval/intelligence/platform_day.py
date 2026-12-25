"""Are the make chances right, and is every planned attempt legal?"""

from __future__ import annotations

from itertools import pairwise

import numpy as np
from second_attempt.contracts import (
    Basis,
    Lift,
    LiftProgress,
    Measure,
    MeetRequest,
    TrendVerdict,
)
from second_attempt.intelligence import meet
from second_attempt.intelligence.progress import lift_progress

from .lifter import TEMPLATES, Lifter, schedule

BINS = ((0.0, 0.35), (0.35, 0.55), (0.55, 0.75), (0.75, 0.9), (0.9, 1.0))
STRATEGIES = ("safe", "balanced", "aggressive")


def bins(pairs: list[tuple[float, bool]]) -> dict[str, dict]:
    out = {}
    for low, high in BINS:
        found = [(p, made) for p, made in pairs if low <= p < high or p == high == 1]
        if found:
            out[f"{low:.0%} to {high:.0%}"] = {
                "attempts": len(found),
                "predicted": float(np.mean([p for p, _ in found])),
                "made": float(np.mean([m for _, m in found])),
            }
    return out


def from_estimate(lifters: int, seed: int) -> dict[str, dict]:
    """The lifter's max on the day is drawn from the estimate itself, so any gap is an error in the arithmetic."""
    rng, pairs = np.random.default_rng([seed, 1]), []
    for k in range(lifters):
        kg = rng.uniform(60, 280)
        current = Measure(
            value=kg, unit="kg", sigma=kg * rng.uniform(0.01, 0.05), confidence=0.5, basis=Basis.estimated
        )
        progress = LiftProgress(
            lift=Lift.squat,
            template_ids=[],
            points=[],
            fitted=[],
            current_e1rm=current,
            slope_kg_per_week=Measure.missing("kg/week", "not simulated"),
            verdict=TrendVerdict.not_enough_data,
            verdict_reason="",
        )
        request = MeetRequest(lifts=[Lift.squat], strategy=STRATEGIES[k % 3], simulations=1000)
        planned = meet.plan(request, {Lift.squat: progress}, seed=k).attempts
        s = meet.meet_day_strength(progress)
        for _ in range(20):
            today = rng.normal(s.mean, s.sd)
            pairs += [(a.p_make, bool(today + rng.normal(0, s.attempt_sd) >= a.weight_kg)) for a in planned]
    return bins(pairs)


def one_from_log(seed: tuple[int, ...], rpe_missing: float) -> list[tuple[float, bool]]:
    """The app sees only the log. The platform costs this lifter 2% on average, as the planner assumes."""
    rng = np.random.default_rng(seed)
    base, weekly = rng.uniform(80, 240), rng.uniform(0, 0.005)
    person = Lifter(rng, lambda d: base * (1 + weekly * d / 7), rpe_missing=rpe_missing)
    days = schedule(rng, 12)
    log = [person.session(d) for d in days]
    progress = lift_progress(log, TEMPLATES, Lift.squat, log[-1].start_time.date())
    request = MeetRequest(lifts=[Lift.squat], strategy=STRATEGIES[seed[-1] % 3], simulations=1000)
    planned = meet.plan(request, {Lift.squat: progress}).attempts
    pairs = []
    for _ in range(10):
        today = person.form(days[-1] + 7) * (1 - rng.normal(0.02, 0.02))
        pairs += [(a.p_make, bool(today * (1 + rng.normal(0, 0.01)) >= a.weight_kg)) for a in planned]
    return pairs


def rules(plans: int, seed: int) -> dict[str, int]:
    """Random requests, with typed attempts off the plate grid, missed openers and pound plates."""
    rng = np.random.default_rng([seed, 3])
    broken = {
        "plans": plans,
        "attempts": 0,
        "later attempt lighter": 0,
        "increment not loadable": 0,
        "more than three attempts": 0,
        "missed opener lowered": 0,
    }
    for k in range(plans):
        kg = float(rng.uniform(30, 320))
        current = Measure(
            value=kg, unit="kg", sigma=kg * rng.uniform(0.01, 0.08), confidence=0.5, basis=Basis.estimated
        )
        progress = LiftProgress(
            lift=Lift.bench,
            template_ids=[],
            points=[],
            fitted=[],
            current_e1rm=current,
            slope_kg_per_week=Measure.missing("kg/week", "not simulated"),
            verdict=TrendVerdict.not_enough_data,
            verdict_reason="",
        )
        increment = float(rng.choice([0.5, 2.5, 5 * 0.45359237]))
        typed = sorted(float(round(kg * f)) for f in rng.uniform(0.8, 1.05, int(rng.integers(0, 3))))
        misses = int(rng.integers(0, 3))
        request = MeetRequest(
            lifts=[Lift.bench],
            strategy=STRATEGIES[k % 3],
            increment_kg=increment,
            simulations=1000,
            overrides_kg={Lift.bench: typed} if typed else {},
            missed_openers={Lift.bench: misses} if misses else {},
        )
        weights = [a.weight_kg for a in meet.plan(request, {Lift.bench: progress}).attempts]
        made = meet.second_attempt_options(progress, typed[0], increment_kg=increment) if typed else {}
        broken["attempts"] += len(weights) + len(made)
        broken["later attempt lighter"] += sum(b < a for a, b in pairwise(weights))
        broken["later attempt lighter"] += sum(a.weight_kg < typed[0] for a in made.values())
        broken["more than three attempts"] += len(weights) + misses > 3
        broken["missed opener lowered"] += bool(misses and typed and weights and weights[0] < typed[0])
        planned = [w for w in weights if w not in typed] + [
            a.weight_kg for a in made.values() if a.weight_kg not in typed
        ]
        broken["increment not loadable"] += sum(abs(w / increment - round(w / increment)) > 1e-6 for w in planned)
    return broken
