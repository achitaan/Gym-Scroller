"""A simulated lifter whose true strength is known on every day.

The rep curve is deliberately not the one the app uses: a lifter can lift exp(-c * (r - 1)) of their max for r reps,
with c drawn per lifter. The app only ever sees what a person would type into Hevy.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import numpy as np
from second_attempt.contracts import (
    ExerciseTemplate,
    Lift,
    LoggedExercise,
    LoggedSet,
    SetType,
    Workout,
)

START = date(2026, 1, 5)
BARBELL = {
    Lift.squat: ExerciseTemplate(id="SQ", title="Squat (Barbell)", type="weight_reps", equipment="barbell"),
    Lift.bench: ExerciseTemplate(id="BP", title="Bench Press (Barbell)", type="weight_reps", equipment="barbell"),
    Lift.deadlift: ExerciseTemplate(id="DL", title="Deadlift (Barbell)", type="weight_reps", equipment="barbell"),
}
PAUSED = ExerciseTemplate(id="PSQ", title="Pause Squat (Barbell)", type="weight_reps", equipment="barbell")
TEMPLATES = [*BARBELL.values(), PAUSED]
LB = 0.45359237


@dataclass
class Lifter:
    rng: np.random.Generator
    strength: Callable[[float], float]  # true one-rep max in kg on day d
    day_sd: float = 0.015  # true day-to-day swing
    carry: float = 0.0  # lag-1 correlation of that swing between sessions
    rpe_sd: float = 0.6  # error of the logged RPE, in reps
    rpe_missing: float = 0.2
    reps: tuple[int, ...] = (1, 2, 3, 4, 5, 6)
    plate_kg: float = 2.5
    lift: Lift = Lift.squat
    curve: float = 0.0
    _swing: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.curve = self.curve or float(np.clip(self.rng.normal(0.034, 0.006), 0.02, 0.05))

    def form(self, d: float) -> float:
        """True max on this very day: the strength path plus today's swing."""
        self._swing = self.carry * self._swing + math.sqrt(1 - self.carry**2) * self.rng.normal(0, self.day_sd)
        return self.strength(d) * (1 + self._swing)

    def top_set(self, d: float, *, reps: int | None = None, reserve: float | None = None) -> LoggedSet:
        """A set planned from the strength path and carried out with today's strength."""
        reps = reps or int(self.rng.choice(self.reps))
        reserve = float(self.rng.choice([1, 2, 2, 3])) if reserve is None else reserve
        planned = self.strength(d) * math.exp(-self.curve * (reps + reserve - 1))
        weight = max(self.plate_kg, round(planned / self.plate_kg) * self.plate_kg)
        to_failure = 1 + math.log(self.form(d) / weight) / self.curve
        if to_failure < reps:
            return LoggedSet(index=0, type=SetType.failure, weight_kg=weight, reps=max(0, math.floor(to_failure)))
        felt = 10 - (to_failure - reps) + self.rng.normal(0, self.rpe_sd)
        rpe = None if self.rng.random() < self.rpe_missing else float(np.clip(round(2 * felt) / 2, 5, 10))
        return LoggedSet(index=0, weight_kg=weight, reps=reps, rpe=rpe)

    def session(self, d: int, extra: list[LoggedExercise] | None = None, **chosen) -> Workout:
        template, top = BARBELL[self.lift], self.top_set(d, **chosen)
        back_off = [
            LoggedSet(index=i, weight_kg=round(0.8 * top.weight_kg / self.plate_kg) * self.plate_kg, reps=5)
            for i in (1, 2, 3)
        ]
        main = LoggedExercise(index=0, template_id=template.id, title=template.title, sets=[top, *back_off])
        return Workout(id=f"{template.id}-{d}", title="Training", start_time=at(d), exercises=[main, *(extra or [])])


def at(d: int, hour: int = 17) -> datetime:
    day = START + timedelta(days=int(d))
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def schedule(rng: np.random.Generator, weeks: int, start: int = 0, per_week: float = 2.0) -> list[int]:
    """Irregular training days: gaps scatter around the usual one, and one session in ten is skipped."""
    days, d = [], start
    while d < start + 7 * weeks:
        if rng.random() > 0.1:
            days.append(d)
        d += max(1, round(7 / per_week + rng.choice([-1, 0, 0, 1])))
    return days
