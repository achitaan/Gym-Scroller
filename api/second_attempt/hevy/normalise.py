"""Hevy payloads (loosely typed, may gain fields) to contracts (strict), and back for routine writes."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from ..contracts import (
    BodyWeight,
    ExerciseTemplate,
    LoggedExercise,
    LoggedSet,
    Routine,
    RoutineChange,
    RoutineExercise,
    RoutineSet,
    SetType,
    Workout,
)
from ..intelligence.routine_edits import apply_changes

Raw = dict[str, Any]


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return None if number is None else round(number)


def _time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _set_type(value: Any) -> SetType:
    return SetType(value) if value in SetType else SetType.normal


def _notes(raw: Raw) -> str | None:
    pinned = raw.get("pinned_notes")
    if pinned is not None:
        return "\n".join(n["content"] for n in pinned if n.get("content")) or None
    return raw.get("notes") or None


def template(raw: Raw) -> ExerciseTemplate | None:
    if not raw.get("id") or not raw.get("title"):
        return None
    return ExerciseTemplate(
        id=str(raw["id"]), title=raw["title"], type=raw.get("type") or "weight_reps",
        primary_muscle=raw.get("primary_muscle_group"), secondary_muscles=raw.get("secondary_muscle_groups") or [],
        equipment=raw.get("equipment"), is_custom=bool(raw.get("is_custom")))


def workout(raw: Raw) -> Workout | None:
    start = _time(raw.get("start_time"))
    if not raw.get("id") or start is None:
        return None
    return Workout(
        id=str(raw["id"]), title=raw.get("title") or "Workout", start_time=start, end_time=_time(raw.get("end_time")),
        updated_at=_time(raw.get("updated_at")),
        exercises=[_logged_exercise(i, e) for i, e in enumerate(raw.get("exercises") or [])])


def _logged_exercise(position: int, raw: Raw) -> LoggedExercise:
    return LoggedExercise(
        index=position, template_id=str(raw.get("exercise_template_id") or ""), title=raw.get("title") or "Exercise",
        notes=_notes(raw), superset_id=_integer(raw.get("superset_id")),
        sets=[_logged_set(i, s, s.get("type")) for i, s in enumerate(raw.get("sets") or [])])


def _logged_set(position: int, raw: Raw, kind: Any) -> LoggedSet:
    return LoggedSet(
        index=position, type=_set_type(kind), weight_kg=_number(raw.get("weight_kg")), reps=_integer(raw.get("reps")),
        rpe=_number(raw.get("rpe")), distance_m=_number(raw.get("distance_meters")),
        duration_s=_number(raw.get("duration_seconds")))


def history_workouts(entries: Iterable[Raw], title: str) -> list[Workout]:
    """Rebuilds one-exercise workouts from GET /v1/exercise_history, which returns one row per set."""
    grouped: dict[str, list[Raw]] = {}
    for entry in entries:
        if entry.get("workout_id") and _time(entry.get("workout_start_time")):
            grouped.setdefault(str(entry["workout_id"]), []).append(entry)
    return [
        Workout(
            id=workout_id, title=rows[0].get("workout_title") or "Workout",
            start_time=_time(rows[0]["workout_start_time"]), end_time=_time(rows[0].get("workout_end_time")),
            exercises=[LoggedExercise(
                index=0, template_id=str(rows[0].get("exercise_template_id") or ""), title=title,
                sets=[_logged_set(i, row, row.get("set_type")) for i, row in enumerate(rows)])])
        for workout_id, rows in grouped.items()
    ]


def body_weight(raw: Raw) -> BodyWeight | None:
    """Only the weight is read. Everything else in a Hevy measurement is ignored on purpose."""
    weight = _number(raw.get("weight_kg"))
    try:
        day = date.fromisoformat(str(raw.get("date"))[:10])
    except ValueError:
        return None
    return BodyWeight(day=day, weight_kg=weight) if weight else None


# ---------- routines ----------
def routine(raw: Raw) -> Routine | None:
    if not raw.get("id"):
        return None
    return Routine(
        id=str(raw["id"]), title=raw.get("title") or "Routine", folder_id=_integer(raw.get("folder_id")),
        notes=raw.get("notes") or None, updated_at=_time(raw.get("updated_at")),
        exercises=[RoutineExercise(
            template_id=str(e.get("exercise_template_id") or ""), title=e.get("title") or "Exercise",
            superset_id=_integer(e.get("superset_id")), rest_s=_integer(e.get("rest_seconds")), notes=_notes(e),
            sets=[_routine_set(s) for s in e.get("sets") or []]) for e in raw.get("exercises") or []])


def _routine_set(raw: Raw) -> RoutineSet:
    span = raw.get("rep_range") or {}
    return RoutineSet(
        type=_set_type(raw.get("type")), weight_kg=_number(raw.get("weight_kg")), reps=_integer(raw.get("reps")),
        rep_range_start=_integer(span.get("start")), rep_range_end=_integer(span.get("end")),
        distance_m=_number(raw.get("distance_meters")), duration_s=_number(raw.get("duration_seconds")),
        custom_metric=_number(raw.get("custom_metric")))


SET_FIELDS = ("type", "weight_kg", "reps", "distance_meters", "duration_seconds", "custom_metric", "rep_range")


def _raw_set(item: RoutineSet) -> Raw:
    has_range = item.rep_range_start is not None or item.rep_range_end is not None
    return {
        "type": item.type.value, "weight_kg": item.weight_kg, "reps": item.reps, "distance_meters": item.distance_m,
        "duration_seconds": item.duration_s, "custom_metric": item.custom_metric,
        "rep_range": {"start": item.rep_range_start, "end": item.rep_range_end} if has_range else None,
    }


def edit(before: Routine, changes: list[RoutineChange]) -> Routine:
    """apply_changes, except that a note is added below the notes the user already has instead of replacing them."""
    after = before
    for change in changes:
        at = change.exercise_index
        if change.kind == "set_note" and change.note and at is not None and 0 <= at < len(after.exercises):
            existing = after.exercises[at].notes
            change = change.model_copy(update={"note": f"{existing}\n{change.note}" if existing else change.note})
        after = apply_changes(after, [change])
    return after


@dataclass
class _Origin:
    """Where an exercise of the edited routine came from: its raw payload, or None when it is new."""
    raw: Raw | None
    sets: list[Raw | None]
    notes: list[str]


def _trace(raw: Raw, changes: list[RoutineChange]) -> list[_Origin]:
    """Replays the edits on positions only, so that every untouched raw set can be sent back unchanged."""
    origins = [_Origin(e, list(e.get("sets") or []), []) for e in raw.get("exercises") or []]
    for change in changes:
        new = len(change.sets or [change.set])
        if change.kind == "add_exercise":
            at = len(origins) if change.exercise_index is None else change.exercise_index
            origins.insert(at, _Origin(None, [None] * new, [change.note] if change.note else []))
            continue
        origin = origins[change.exercise_index]
        if change.kind == "add_set":
            at = len(origin.sets) if change.set_index is None else change.set_index
            origin.sets[at:at] = [None] * new
        elif change.kind == "update_set":
            origin.sets[change.set_index] = None
        elif change.kind == "remove_set":
            del origin.sets[change.set_index]
        elif change.kind == "set_note" and change.note:
            origin.notes.append(change.note)
    return origins


def routine_put_body(raw: Raw, after: Routine, changes: list[RoutineChange]) -> Raw:
    """The full PUT body for `after`, reusing the raw exercise and set wherever nothing changed.

    A PUT replaces the whole routine, so anything left out here would be deleted from the user's account.
    """
    exercises = []
    for item, origin in zip(after.exercises, _trace(raw, changes), strict=True):
        old = origin.raw or {"superset_id": item.superset_id, "rest_seconds": item.rest_s, "pinned_notes": []}
        body = {
            "exercise_template_id": item.template_id, "superset_id": old.get("superset_id"),
            "rest_seconds": old.get("rest_seconds"),
            "sets": [{f: kept[f] for f in SET_FIELDS if f in kept} if kept else _raw_set(s)
                     for s, kept in zip(item.sets, origin.sets, strict=True)]}
        added = [{"content": note} for note in origin.notes]
        if old.get("pinned_notes") is not None:
            body["pinned_notes"] = [{"content": n["content"]} for n in old["pinned_notes"] if n.get("content")] + added
        elif added:
            body["pinned_notes"] = [{"content": n} for n in [old.get("notes")] if n] + added
        elif "notes" in old:
            body["notes"] = old["notes"]
        exercises.append(body)

    # Hevy's documented GET response has no routine-level notes. Send them only if they were read back.
    top = {key: raw[key] for key in ("title", "folder_id", "notes") if key in raw}
    return {"routine": {**top, "exercises": exercises}}


def same_content(a: Routine, b: Routine) -> bool:
    return a.model_copy(update={"updated_at": None}) == b.model_copy(update={"updated_at": None})
