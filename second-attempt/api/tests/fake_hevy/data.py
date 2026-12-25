"""Raw Hevy payloads with every documented field. All of it is synthetic."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

Raw = dict[str, Any]
UPDATED = "2026-06-01T10:00:00Z"
LB = 0.45359237
SQUAT, BENCH, DEADLIFT, PAUSE, STAIRS, PLANK = "D04AC939", "79D0BB3A", "C6272009", "PAUSE", "STAIR", "PLANK"
TITLES = {SQUAT: "Squat (Barbell)", BENCH: "Bench Press (Barbell)", DEADLIFT: "Deadlift (Barbell)",
          PAUSE: "Pause Squat (Barbell)", STAIRS: "Stair Machine", PLANK: "Plank"}


def template(template_id: str) -> Raw:
    kinds = {STAIRS: "duration", PLANK: "duration"}
    return {"id": template_id, "title": TITLES[template_id], "type": kinds.get(template_id, "weight_reps"),
            "primary_muscle_group": "quadriceps", "secondary_muscle_groups": [], "is_custom": False,
            "equipment": "none" if template_id == PLANK else "machine" if template_id == STAIRS else "barbell",
            "thumbnail_url": None}


def notes(*contents: str) -> Raw:
    """Both forms Hevy returns: the current list and the deprecated joined string."""
    return {"notes": "\n".join(contents) or None,
            "pinned_notes": [{"id": f"00000000-0000-4000-8000-{i:012d}", "content": c, "created_at": UPDATED}
                             for i, c in enumerate(contents)]}


def workout_set(index: int, weight: float | None, reps: int | None, kind: str = "normal",
                rpe: float | None = None) -> Raw:
    return {"index": index, "type": kind, "weight_kg": weight, "reps": reps, "distance_meters": None,
            "duration_seconds": None, "rpe": rpe, "custom_metric": None}


def workout(workout_id: str, start: datetime, exercises: list[tuple[str, list[Raw]]], *pinned: str) -> Raw:
    return {
        "id": workout_id, "title": "Training", "routine_id": None, "description": None, "media": [],
        "start_time": start.isoformat(), "end_time": (start + timedelta(hours=1)).isoformat(),
        "updated_at": UPDATED, "created_at": UPDATED,
        "exercises": [{"index": i, "title": TITLES[t], "exercise_template_id": t, "superset_id": None, "sets": sets,
                       **notes(*(pinned if i == 0 else ()))} for i, (t, sets) in enumerate(exercises)]}


def simple_workout(workout_id: str, day: int = 1, weight: float = 100.0) -> Raw:
    sets = [workout_set(0, weight, 5, rpe=8), workout_set(1, weight, 3)]
    return workout(workout_id, datetime(2026, 11, day, 17, tzinfo=UTC), [(SQUAT, sets)], "a", "b")


def history(count: int, now: datetime, prefix: str = "w") -> list[Raw]:
    """Newest first, three sessions a week, loads in whole pounds as an American lifter would log them.

    The latest top singles are known: squat 405 lb, bench 275 lb and deadlift 495 lb, all at RPE 10.
    """
    best = {SQUAT: 405, BENCH: 275, DEADLIFT: 495}
    out = []
    for i in range(count):
        lift = list(best)[i % 3]
        top = best[lift] - 5 * (i // 36)            # 5 lb less for every 12 sessions of a lift further back
        sets = [workout_set(0, round(135 * LB, 4), 5, "warmup"), workout_set(1, round(top * LB, 4), 1, rpe=10)]
        start = (now - timedelta(days=1 + 7 * (i // 3) + 2 * (i % 3))).replace(microsecond=0)
        out.append(workout(f"{prefix}{i:04d}", start, [(lift, sets)]))
    return out


def routine_set(index: int, kind: str = "normal", weight: float | None = None, reps: int | None = None,
                **more: Any) -> Raw:
    return {"index": index, "type": kind, "weight_kg": weight, "reps": reps, "rep_range": None, "distance_meters": None,
            "duration_seconds": None, "custom_metric": None, **more}


def routine(routine_id: str = "r1") -> Raw:
    """One of everything that must survive an edit: a rep range, a superset, a custom metric, notes, an odd load."""
    def exercise(index: int, template_id: str, rest: int | None, superset: int | None, pinned: list[str],
                 sets: list[Raw]) -> Raw:
        return {"index": index, "title": TITLES[template_id], "exercise_template_id": template_id, "rest_seconds": rest,
                "superset_id": superset, "sets": sets, **notes(*pinned)}
    return {
        "id": routine_id, "title": "Squat day", "folder_id": 42, "updated_at": UPDATED, "created_at": UPDATED,
        "exercises": [
            exercise(0, SQUAT, 180, None, ["Stay tight", "Film it"], [
                routine_set(0, "warmup", 60, 5), routine_set(1, weight=142.88, rep_range={"start": 3, "end": 5}),
                routine_set(2, weight=120, reps=5)]),
            exercise(1, STAIRS, 0, 1, [], [routine_set(0, duration_seconds=600, custom_metric=55)]),
            exercise(2, PLANK, None, 1, ["Breathe"], [routine_set(0, "failure", duration_seconds=45)])]}


def body_measurement(day: str, weight: float) -> Raw:
    lengths = ("neck_cm", "shoulder_cm", "chest_cm", "left_bicep_cm", "right_bicep_cm", "left_forearm_cm",
               "right_forearm_cm", "abdomen", "waist", "hips", "left_thigh", "right_thigh", "left_calf", "right_calf")
    return {"date": day, "weight_kg": weight, "lean_mass_kg": 70.0, "fat_percent": 15.0, "picture_url": None,
            **dict.fromkeys(lengths, 40.0)}
