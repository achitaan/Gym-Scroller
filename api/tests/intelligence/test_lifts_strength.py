import pytest

from second_attempt.contracts import ExerciseTemplate, Lift, LoggedSet, SetType
from second_attempt.intelligence.lifts import classify, is_variant_of
from second_attempt.intelligence.strength import e1rm, is_missed, set_e1rm


def template(title, equipment="barbell", type="weight_reps", custom=False):
    return ExerciseTemplate(id="x", title=title, type=type, equipment=equipment, is_custom=custom)


@pytest.mark.parametrize(("title", "lift"), [
    ("Squat (Barbell)", Lift.squat), ("Low Bar Squat", Lift.squat), ("High-Bar Back Squats", Lift.squat),
    ("Bench Press (Barbell)", Lift.bench), ("Competition Bench", Lift.bench),
    ("Deadlift (Barbell)", Lift.deadlift), ("Sumo Deadlift", Lift.deadlift), ("Conventional Dead Lift", Lift.deadlift),
])
def test_competition_lifts(title, lift):
    assert classify(template(title)) is lift
    assert is_variant_of(template(title)) is None


@pytest.mark.parametrize(("title", "relative"), [
    ("Front Squat", Lift.squat), ("Pause Squat (Barbell)", Lift.squat), ("Romanian Deadlift (Barbell)", Lift.deadlift),
    ("Barbell RDL", Lift.deadlift), ("Incline Bench Press (Barbell)", Lift.bench),
    ("Bench Press - Close Grip (Barbell)", Lift.bench), ("Squat (Smith Machine)", Lift.squat),
    ("Bench Press (Dumbbell)", Lift.bench), ("Bulgarian Split Squat", Lift.squat),
    ("Deadlift (Trap Bar)", Lift.deadlift),
    ("Bench Dip", None), ("Deadlift High Pull", None), ("Bicep Curl (Barbell)", None), ("", None),
])
def test_variants_are_not_the_competition_lift(title, relative):
    assert classify(template(title)) is None
    assert is_variant_of(template(title)) is relative


def test_equipment_and_type_are_respected():
    assert classify(template("Bench Press", "dumbbell")) is None
    assert classify(template("Squat", type="bodyweight_reps")) is None
    assert classify(template("Low Bar Squat", None)) is Lift.squat
    assert classify(template("Comp Squat", "other", custom=True)) is Lift.squat


def test_true_single_is_its_own_max():
    assert e1rm(200, 1, 10).value == pytest.approx(200)


def test_e1rm_matches_hand_calculation():
    # Five reps at RPE 8 is seven reps to failure. Epley 100*(1+7/30)=123.33, Brzycki 100*36/30=120.
    assert e1rm(100, 5, 8).value == pytest.approx((123.3333 + 120) / 2, abs=1e-3)


def test_uncertainty_grows_with_reps_and_without_rpe():
    assert e1rm(100, 2, 9).sigma < e1rm(100, 6, 9).sigma
    with_rpe, without = e1rm(100, 5, 10), e1rm(100, 5)
    assert with_rpe.value == without.value
    assert with_rpe.sigma < without.sigma and with_rpe.confidence > without.confidence


@pytest.mark.parametrize("args", [(100, 11, 10), (100, 0, None), (0, 5, 8), (None, 5, 8), (100, None, 8), (100, 5, 4),
                                  (100, 10, 7)])
def test_unusable_sets_are_missing_with_a_reason(args):
    m = e1rm(*args)
    assert m.value is None and m.reason


def test_warmups_are_ignored_and_misses_found():
    assert set_e1rm(LoggedSet(index=0, type=SetType.warmup, weight_kg=100, reps=5)).value is None
    assert is_missed(LoggedSet(index=0, weight_kg=200, reps=0))
    assert is_missed(LoggedSet(index=0, type=SetType.failure, weight_kg=200, reps=3))
    assert not is_missed(LoggedSet(index=0, weight_kg=200, reps=3))
