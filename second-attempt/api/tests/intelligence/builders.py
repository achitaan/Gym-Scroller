"""Simulated lifters whose true strength is known."""
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import numpy as np

from second_attempt.contracts import (
    ExerciseTemplate,
    Lift,
    LoggedExercise,
    LoggedSet,
    Workout,
)

START = date(2026, 1, 5)
SQUAT = ExerciseTemplate(id="SQ", title="Squat (Barbell)", type="weight_reps", equipment="barbell")
BENCH = ExerciseTemplate(id="BP", title="Bench Press (Barbell)", type="weight_reps", equipment="barbell")
DEADLIFT = ExerciseTemplate(id="DL", title="Deadlift (Barbell)", type="weight_reps", equipment="barbell")
PAUSE_SQUAT = ExerciseTemplate(id="PSQ", title="Pause Squat (Barbell)", type="weight_reps", equipment="barbell")
TEMPLATES = [SQUAT, BENCH, DEADLIFT, PAUSE_SQUAT]
OF_LIFT = {Lift.squat: SQUAT, Lift.bench: BENCH, Lift.deadlift: DEADLIFT}


def workout(day: date, sets: list[LoggedSet], template: ExerciseTemplate = SQUAT, *, id: str | None = None,
            extra: list[LoggedExercise] | None = None) -> Workout:
    first = LoggedExercise(index=0, template_id=template.id, title=template.title, sets=sets)
    return Workout(id=id or f"w-{template.id}-{day}", title="Training",
                   start_time=datetime(day.year, day.month, day.day, 17, tzinfo=UTC), exercises=[first, *(extra or [])])


def single(weight: float) -> LoggedSet:
    """A true single at RPE 10: its estimated max is exactly the weight, so simulated strength is known."""
    return LoggedSet(index=0, weight_kg=weight, reps=1, rpe=10)


def simulate(strength: Callable[[float], float], days: list[int], *, noise: float = 0.02, seed: int = 0,
             template: ExerciseTemplate = SQUAT) -> list[Workout]:
    rng = np.random.default_rng(seed)
    return [workout(START + timedelta(days=d), [single(strength(d) * (1 + rng.normal(0, noise)))], template)
            for d in days]


def twice_weekly(weeks: int, start: int = 0) -> list[int]:
    return [start + 7 * w + d for w in range(weeks) for d in (0, 3)]
