"""A synthetic lifter. No real person's data: every number comes from the curves below and a fixed random seed.

The story the numbers tell: the squat climbed for 16 weeks, then stalled, with two missed top sets. The bench was
flat until extra back-off work was added. The deadlift improved steadily.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

import numpy as np

from ..contracts import (
    BodyWeight,
    Lift,
    LoggedExercise,
    LoggedSet,
    Routine,
    RoutineExercise,
    RoutineSet,
    SetType,
    Workout,
)
from ..intelligence.strength import formula
from .catalogue import TITLES

WEEKS = 26
SEED = 2026
SQUAT_MISSES = {21: 3, 24: 4}       # week -> planned reps; the last one was missed, as in the bundled clip
BENCH_CHANGE_WEEK = 15              # the first week with extra back-off sets
TOP_SETS = [(5, 8.0), (4, 8.0), (3, 8.0), (5, 8.5), (4, 8.5), (3, 9.0)]     # reps and intended RPE, repeating
DAYS_AGO = {Lift.squat: 5, Lift.bench: 3, Lift.deadlift: 1}                 # in the most recent week

# True one-rep max in kg at the given weeks, straight lines in between.
STRENGTH = {
    Lift.squat: ([0, 15, 25], [150, 171, 171]),
    Lift.bench: ([0, 14, 17, 25], [111.5, 112, 117, 119.5]),
    Lift.deadlift: ([0, 25], [188, 211]),
}
MAIN = {Lift.squat: "demo-squat", Lift.bench: "demo-bench", Lift.deadlift: "demo-deadlift"}
TITLE = {Lift.squat: "Squat day", Lift.bench: "Bench day", Lift.deadlift: "Deadlift day"}
# template, sets, reps, start weight, weekly gain in kg
ACCESSORIES = {
    Lift.squat: [("demo-leg-press", 3, 10, 180, 1.5), ("demo-leg-curl", 3, 12, 45, 0.4)],
    Lift.bench: [("demo-press", 3, 6, 55, 0.3), ("demo-row", 3, 8, 75, 0.5), ("demo-triceps", 3, 12, 27.5, 0.3)],
    Lift.deadlift: [("demo-rdl", 3, 8, 110, 0.8), ("demo-pulldown", 3, 10, 65, 0.4)],
}


def _load(kg: float) -> float:
    return round(kg / 2.5) * 2.5


def _rpe(weight: float, reps: int, one_rep_max: float) -> float:
    """The RPE an honest lifter would log: 10 minus the reps left, to the nearest half."""
    left = next((i / 10 for i in range(60) if formula(weight, reps + i / 10) >= one_rep_max), 6.0)
    return min(10.0, max(6.0, round((10 - left) * 2) / 2))


def _main_sets(lift: Lift, week: int, one_rep_max: float) -> tuple[list[LoggedSet], str | None]:
    reps, rpe = TOP_SETS[week % len(TOP_SETS)]
    note, missed = None, lift is Lift.squat and week in SQUAT_MISSES
    if missed:
        reps, rpe = SQUAT_MISSES[week], 10.0
        note = f"Planned {reps}. Got stuck partway up on the last one."
    top = _load(one_rep_max / formula(1, reps + 10 - rpe) + (5 if missed else 0))
    back_off = _load(top * 0.82)
    sets = [LoggedSet(index=i, type=SetType.warmup, weight_kg=_load(top * share), reps=n)
            for i, (share, n) in enumerate([(0.4, 5), (0.6, 4), (0.8, 2)])]
    if missed:
        sets.append(LoggedSet(index=3, type=SetType.failure, weight_kg=top, reps=reps - 1, rpe=10))
    else:
        sets.append(LoggedSet(index=3, weight_kg=top, reps=reps, rpe=_rpe(top, reps, one_rep_max)))
    extra = 2 if lift is Lift.bench and week >= BENCH_CHANGE_WEEK else 0
    sets += [LoggedSet(index=4 + i, weight_kg=back_off, reps=5) for i in range(3 + extra)]
    return sets, note


def workouts(now: datetime) -> list[Workout]:
    rng = random.Random(SEED)
    out = []
    for week in range(WEEKS):
        for lift, days_ago in DAYS_AGO.items():
            one_rep_max = float(np.interp(week, *STRENGTH[lift])) * rng.gauss(1, 0.006)
            sets, note = _main_sets(lift, week, one_rep_max)
            main = MAIN[lift]
            exercises = [LoggedExercise(index=0, template_id=main, title=TITLES[main], notes=note, sets=sets)]
            for template_id, count, reps, start, gain in ACCESSORIES[lift]:
                weight = _load(start + gain * week)
                exercises.append(LoggedExercise(
                    index=len(exercises), template_id=template_id, title=TITLES[template_id],
                    sets=[LoggedSet(index=i, weight_kg=weight, reps=max(1, reps - rng.choice([0, 0, 0, 1])))
                          for i in range(count)]))
            begin = (now - timedelta(days=7 * (WEEKS - 1 - week) + days_ago)).replace(
                hour=17, minute=rng.randrange(0, 50), second=0, microsecond=0)
            end = begin + timedelta(minutes=rng.randrange(62, 88))
            out.append(Workout(id=f"demo-workout-{week + 1:02d}-{lift.value}", title=TITLE[lift], start_time=begin,
                               end_time=end, updated_at=end, exercises=exercises))
    return out


def routines(now: datetime) -> list[Routine]:
    """What the lifter plans to do next: one routine per lift day."""
    out = []
    for lift in Lift:
        one_rep_max = STRENGTH[lift][1][-1]
        top, back_off = _load(one_rep_max * 0.86), _load(one_rep_max * 0.72)
        main = RoutineExercise(
            template_id=MAIN[lift], title=TITLES[MAIN[lift]], rest_s=240, notes="Film the top set from the side.",
            sets=[RoutineSet(type=SetType.warmup, weight_kg=_load(top * share), reps=n)
                  for share, n in [(0.4, 5), (0.6, 4), (0.8, 2)]]
            + [RoutineSet(weight_kg=top, reps=3)] + [RoutineSet(weight_kg=back_off, reps=5) for _ in range(3)])
        rest = [RoutineExercise(
            template_id=template_id, title=TITLES[template_id], rest_s=120,
            sets=[RoutineSet(weight_kg=_load(start + gain * WEEKS), rep_range_start=reps - 2, rep_range_end=reps)
                  for _ in range(count)]) for template_id, count, reps, start, gain in ACCESSORIES[lift]]
        out.append(Routine(id=f"demo-routine-{lift.value}", title=TITLE[lift], updated_at=now - timedelta(days=9),
                           exercises=[main, *rest]))
    return out


def body_weights(now: datetime) -> list[BodyWeight]:
    rng = random.Random(SEED + 1)
    return [BodyWeight(day=(now - timedelta(days=7 * (WEEKS - 1 - week))).date(),
                       weight_kg=round(88.5 + 0.05 * week + rng.gauss(0, 0.35), 1)) for week in range(WEEKS)]
