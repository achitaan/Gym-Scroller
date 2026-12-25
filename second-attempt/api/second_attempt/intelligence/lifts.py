"""Map Hevy exercise templates to competition lifts by title and equipment."""
from __future__ import annotations

import re
from collections.abc import Iterable

from second_attempt.contracts import ExerciseTemplate, Lift, LoggedExercise

# A title maps to a competition lift only if every word is the lift itself or one of these neutral words.
# An allow list fails safe: an unknown word ("Zercher", "Smith") means "not the competition lift".
_NEUTRAL = {"barbell", "competition", "comp", "powerlifting", "raw", "belted", "beltless", "the", "bb"}
_CORE: dict[Lift, set[str]] = {
    Lift.squat: {"squat"},
    Lift.bench: {"bench", "press"},
    Lift.deadlift: {"deadlift"},
}
_NEUTRAL_FOR: dict[Lift, set[str]] = {
    Lift.squat: {"back", "low", "high", "bar", "full"},
    Lift.bench: {"flat"},
    Lift.deadlift: {"conventional", "sumo"},
}
_KEYWORD = {Lift.squat: "squat", Lift.bench: "bench", Lift.deadlift: "deadlift"}
# Contain a lift word but train something else.
_UNRELATED = {"dip", "dips", "row", "pull", "jump", "thrust", "crunch", "raise", "wrist", "supported"}
_EXTERNAL_LOAD_TYPES = {"weight_reps"}
_UNSPECIFIED = ("none", "other")  # people often leave equipment unset on their own custom exercises


def _words(title: str) -> list[str]:
    text = re.sub(r"\bdead[\s-]+lift", "deadlift", title.lower())
    text = re.sub(r"\bbenchpress", "bench press", text)
    singular = {"squats": "squat", "deadlifts": "deadlift", "presses": "press"}
    return [singular.get(w, w) for w in re.findall(r"[a-z0-9]+", text)]


def classify_title(title: str) -> Lift | None:
    words = set(_words(title))
    for lift, keyword in _KEYWORD.items():
        if keyword in words and words <= _CORE[lift] | _NEUTRAL | _NEUTRAL_FOR[lift]:
            return lift
    return None


def classify(template: ExerciseTemplate) -> Lift | None:
    """Competition lift for a template, or None. Variants such as front or paused squats return None."""
    if template.type and template.type not in _EXTERNAL_LOAD_TYPES:
        return None
    accepted = ("barbell", *(_UNSPECIFIED if template.is_custom else ()))
    if template.equipment and template.equipment.lower() not in accepted:
        return None
    return classify_title(template.title)


def is_variant_of(template: ExerciseTemplate) -> Lift | None:
    """The competition lift this is a close relative of (front squat, RDL, incline bench), or None."""
    if classify(template):
        return None
    words = set(_words(template.title))
    if words & _UNRELATED:
        return None
    for lift, keyword in _KEYWORD.items():
        if keyword in words:
            return lift
    return Lift.deadlift if "rdl" in words else None


def exercise_lift(exercise: LoggedExercise, by_id: dict[str, ExerciseTemplate]) -> Lift | None:
    """Lift of a logged exercise. Falls back to its logged title when the template is gone."""
    template = by_id.get(exercise.template_id)
    return classify(template) if template else classify_title(exercise.title)


def index_templates(templates: Iterable[ExerciseTemplate]) -> dict[str, ExerciseTemplate]:
    return {t.id: t for t in templates}
