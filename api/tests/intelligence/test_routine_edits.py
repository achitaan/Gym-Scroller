import pytest

from second_attempt.contracts import Routine, RoutineChange, RoutineExercise, RoutineSet
from second_attempt.intelligence.routine_edits import apply_changes


def routine():
    return Routine(id="r", title="Squat day", exercises=[RoutineExercise(
        template_id="SQ", title="Squat (Barbell)",
        sets=[RoutineSet(weight_kg=150, reps=5), RoutineSet(weight_kg=140, reps=5)])])


def change(kind, **fields):
    return RoutineChange(kind=kind, rationale="test", **fields)


def test_every_kind_of_change_leaves_the_input_alone():
    original = routine()
    after = apply_changes(original, [
        change("add_exercise", template_id="PSQ", title="Pause Squat", sets=[RoutineSet(weight_kg=135, reps=3)] * 2),
        change("add_set", exercise_index=0, set=RoutineSet(weight_kg=130, reps=5)),
        change("update_set", exercise_index=0, set_index=0, set=RoutineSet(weight_kg=155, reps=4)),
        change("remove_set", exercise_index=0, set_index=1),
        change("set_note", exercise_index=0, note="Stay tight"),
    ])
    assert original == routine()
    assert [e.template_id for e in after.exercises] == ["SQ", "PSQ"]
    assert [s.weight_kg for s in after.exercises[0].sets] == [155, 130]
    assert after.exercises[0].notes == "Stay tight" and len(after.exercises[1].sets) == 2
    after.exercises[1].sets[0].reps = 99
    assert after.exercises[1].sets[1].reps == 3
    assert apply_changes(original, []) == original


@pytest.mark.parametrize("bad", [
    change("add_exercise", template_id="PSQ"), change("add_exercise", sets=[RoutineSet()]),
    change("add_set", exercise_index=0), change("add_set", exercise_index=5, set=RoutineSet()),
    change("update_set", exercise_index=0, set_index=2, set=RoutineSet()),
    change("update_set", exercise_index=0, set_index=0),
    change("remove_set", exercise_index=0, set_index=-1), change("remove_set", set_index=0),
    change("set_note", exercise_index=0),
])
def test_invalid_changes_are_refused(bad):
    with pytest.raises(ValueError, match=bad.kind):
        apply_changes(routine(), [bad])


def test_an_exercise_never_ends_up_empty():
    with pytest.raises(ValueError, match="without sets"):
        apply_changes(routine(), [change("remove_set", exercise_index=0, set_index=0)] * 2)
