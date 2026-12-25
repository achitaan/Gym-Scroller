"""Find past sets that resemble the one in front of you."""
from __future__ import annotations

import math

from second_attempt.contracts import ExerciseTemplate, Lift, SetType, SimilarSet, Workout

from .lifts import exercise_lift, index_templates
from .strength import is_missed

LOAD_SCALE = 0.05       # a 5% load difference is roughly two reps, clearly a different set
REP_SCALE = 2.5
MIN_SIMILARITY = 0.3


def similar_sets(workouts: list[Workout], templates: list[ExerciseTemplate], lift: Lift, load_kg: float | None,
                 reps: int | None, limit: int = 5) -> list[SimilarSet]:
    """Closest working set per workout, best match first and newest first among ties."""
    if not load_kg or load_kg <= 0 or limit <= 0:
        return []
    by_id = index_templates(templates)
    found = []
    for workout in workouts:
        best: SimilarSet | None = None
        for exercise in workout.exercises:
            if exercise_lift(exercise, by_id) is not lift:
                continue
            for logged in exercise.sets:
                if logged.type is SetType.warmup or not logged.weight_kg or logged.reps is None:
                    continue
                gap = logged.weight_kg / load_kg - 1
                rep_gap = 0 if reps is None else logged.reps - reps
                score = math.exp(-0.5 * ((gap / LOAD_SCALE) ** 2 + (rep_gap / REP_SCALE) ** 2))
                if score < MIN_SIMILARITY or (best and best.similarity >= score):
                    continue
                load = "Same load" if abs(gap) < 0.002 else f"{abs(gap):.1%} {'heavier' if gap > 0 else 'lighter'}"
                parts = [load, f"{logged.reps} rep{'s' * (logged.reps != 1)}"]
                if logged.rpe is not None:
                    parts.append(f"RPE {logged.rpe:g}")
                if is_missed(logged):
                    parts.append("logged as a miss or to failure")
                best = SimilarSet(workout_id=workout.id, workout_title=workout.title, day=workout.start_time.date(),
                                  exercise_title=exercise.title, set=logged, similarity=score, why=", ".join(parts))
        if best:
            found.append(best)
    found.sort(key=lambda s: (round(s.similarity, 3), s.day), reverse=True)
    return found[:limit]
