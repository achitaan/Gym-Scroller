"""Apply proposed edits to a routine without touching the original."""
from __future__ import annotations

from second_attempt.contracts import Routine, RoutineChange, RoutineExercise


def _exercise(routine: Routine, change: RoutineChange) -> RoutineExercise:
    index = change.exercise_index
    if index is None or not 0 <= index < len(routine.exercises):
        raise ValueError(f"{change.kind}: this routine has no exercise at position {index}.")
    return routine.exercises[index]


def _check_set(exercise: RoutineExercise, change: RoutineChange) -> int:
    index = change.set_index
    if index is None or not 0 <= index < len(exercise.sets):
        raise ValueError(f"{change.kind}: {exercise.title} has no set at position {index}.")
    return index


def apply_changes(routine: Routine, changes: list[RoutineChange]) -> Routine:
    """Return an edited copy. Changes apply in order; indexes refer to the routine as edited so far."""
    result = routine.model_copy(deep=True)
    for change in changes:
        if change.kind == "add_exercise":
            sets = change.sets or ([change.set] if change.set else [])
            if not change.template_id or not sets:
                raise ValueError("add_exercise: a template and at least one set are required.")
            at = len(result.exercises) if change.exercise_index is None else change.exercise_index
            if not 0 <= at <= len(result.exercises):
                raise ValueError(f"add_exercise: position {at} is outside this routine.")
            result.exercises.insert(at, RoutineExercise(
                template_id=change.template_id, title=change.title or "Added exercise", notes=change.note,
                sets=[s.model_copy() for s in sets]))
            continue
        exercise = _exercise(result, change)
        if change.kind == "add_set":
            new = change.sets or ([change.set] if change.set else [])
            if not new:
                raise ValueError("add_set: no set was given.")
            at = len(exercise.sets) if change.set_index is None else change.set_index
            if not 0 <= at <= len(exercise.sets):
                raise ValueError(f"add_set: {exercise.title} has no position {at}.")
            exercise.sets[at:at] = [s.model_copy() for s in new]
        elif change.kind == "update_set":
            at = _check_set(exercise, change)
            if change.set is None:
                raise ValueError("update_set: no set was given.")
            exercise.sets[at] = change.set.model_copy()
        elif change.kind == "remove_set":
            at = _check_set(exercise, change)
            if len(exercise.sets) == 1:
                raise ValueError(f"remove_set: {exercise.title} would be left without sets.")
            del exercise.sets[at]
        elif change.kind == "set_note":
            if change.note is None:
                raise ValueError("set_note: no note was given.")
            exercise.notes = change.note
    return result
