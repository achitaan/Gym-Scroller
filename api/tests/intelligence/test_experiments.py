from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from second_attempt.contracts import (
    ExerciseTemplate,
    ExperimentStatus,
    ExperimentVerdict,
    FailurePattern,
    Lift,
    LoggedExercise,
    LoggedSet,
    Measure,
    TrendVerdict,
    UnitSystem,
)
from second_attempt.intelligence.experiments import conclude, design, observe
from second_attempt.intelligence.progress import lift_progress

from .builders import PAUSE_SQUAT, SQUAT, START, TEMPLATES, simulate, single, twice_weekly, workout
from .video import analysis


def at(day):
    return datetime(day.year, day.month, day.day, 20, tzinfo=UTC)


def progress_of(log):
    return lift_progress(log, TEMPLATES, Lift.squat, log[-1].start_time.date())


def design_from(log, templates=TEMPLATES):
    now = at(log[-1].start_time.date())
    return design(analysis(FailurePattern.grind_sticking), progress_of(log), templates, now, "e")


def run(seed, slope_per_week, effect, *, noise=0.015, baseline_weeks=8):
    """Whole life cycle: log, design from a video, start, train on with the added exercise, read."""
    days = twice_weekly(baseline_weeks)
    log = simulate(lambda d: 180 + slope_per_week * d / 7, days, noise=noise, seed=seed)
    exp = design_from(log)
    exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": log[-1].start_time.date()})
    rng = np.random.default_rng(10_000 + seed)
    paused = LoggedExercise(index=1, template_id="PSQ", title=PAUSE_SQUAT.title,
                            sets=[LoggedSet(index=0, weight_kg=130, reps=3)])
    for i, d in enumerate(twice_weekly(5, start=7 * baseline_weeks)):
        true = 180 + slope_per_week * d / 7 + (effect if i else 0)
        log.append(workout(START + timedelta(days=d), [single(true * (1 + rng.normal(0, noise)))], extra=[paused]))
    exp = observe(exp, log, [], TEMPLATES)
    assert exp.status is ExperimentStatus.ready_to_read
    return conclude(exp)


@pytest.mark.parametrize("slope", [0.0, 1.5, -1.0])
def test_false_positive_rate_with_no_true_effect(slope):
    supported = sum(run(s, slope, 0).verdict is ExperimentVerdict.supported for s in range(250))
    assert supported / 250 <= 0.10


def test_naive_comparison_would_have_been_fooled():
    """The existing trend alone lifts the raw mean, and the reported effect must not contain it."""
    effects = [run(s, 1.5, 0).effect.value for s in range(100)]
    assert abs(np.mean(effects)) < 1.0  # the raw before/after difference is about 8 kg here


def test_large_true_effect_is_found_and_sized():
    results = [run(s, 0.5, 16) for s in range(60)]
    assert sum(r.verdict is ExperimentVerdict.supported for r in results) >= 50
    assert np.mean([r.effect.value for r in results]) == pytest.approx(16, abs=1.5)
    assert np.mean([r.probability_better for r in results]) > 0.95


def test_harmful_change_is_not_supported():
    results = [run(s, 0.5, -12).verdict for s in range(30)]
    assert results.count(ExperimentVerdict.not_supported) >= 25


def test_result_is_deterministic_and_states_its_limits():
    a, b = run(3, 0.5, 8), run(3, 0.5, 8)
    assert a == b
    assert "not blinded" in a.explanation and "not randomised" in a.explanation


def test_design_prefers_log_metric_and_uses_a_real_template():
    log = simulate(lambda d: 180, twice_weekly(8))
    exp = design_from(log)
    assert exp.metric == "e1rm" and exp.status is ExperimentStatus.proposed
    assert [c.template_id for c in exp.changes] == ["PSQ"]
    assert exp.changes[0].sets[0].weight_kg == pytest.approx(135, abs=5)
    assert exp.minimum_effect >= 0.015 * 175
    assert all(o.arm == "baseline" for o in exp.observations)


def test_design_without_matching_template_makes_no_change():
    log = simulate(lambda d: 180, twice_weekly(8))
    exp = design(analysis(FailurePattern.grind_sticking), progress_of(log), [SQUAT], at(log[-1].start_time.date()), "e")
    assert exp.changes == [] and "yourself" in exp.intervention.instruction


def test_design_refuses_weak_evidence():
    now = at(START)
    assert design(analysis(FailurePattern.inconclusive), None, TEMPLATES, now, "e") is None
    assert design(analysis(FailurePattern.grind_sticking, likelihood=0.1), None, TEMPLATES, now, "e") is None
    assert design(analysis(FailurePattern.grind_sticking, blocking=True), None, TEMPLATES, now, "e") is None
    assert design(analysis(FailurePattern.grind_sticking, speed=None), None, TEMPLATES, now, "e") is None
    assert design(None, None, [], now, "e") is None
    assert design(None, lift_progress([], [], Lift.squat, START), [], now, "e") is None


def test_design_from_a_stall_without_video():
    p = progress_of(simulate(lambda d: 180, twice_weekly(10), noise=0.01, seed=1))
    assert p.verdict is TrendVerdict.flat
    exp = design(None, p, TEMPLATES, at(p.points[-1].day), "e")
    assert exp.metric == "e1rm" and exp.changes[0].template_id == "SQ" and exp.source_analysis_id is None


def test_observe_counts_once_and_waits_for_the_change():
    log = simulate(lambda d: 180, twice_weekly(8))
    start = log[-1].start_time.date()
    exp = design(analysis(FailurePattern.grind_sticking), progress_of(log), TEMPLATES, at(start), "e")
    assert observe(exp, log, [], TEMPLATES) == exp
    exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": start})
    unchanged = [workout(start + timedelta(days=4), [single(181)])]
    exp = observe(exp, log + unchanged, [], TEMPLATES)
    assert not [o for o in exp.observations if o.arm == "intervention"]
    paused = LoggedExercise(index=1, template_id="PSQ", title="", sets=[])
    later = [workout(start + timedelta(days=d), [single(182)], extra=[paused]) for d in (7, 11, 14)]
    exp = observe(exp, log + unchanged + later, [], TEMPLATES)
    again = observe(exp, log + unchanged + later, [], TEMPLATES)
    assert again == exp
    assert sum(o.arm == "intervention" for o in exp.observations) == 2
    assert len({o.source_ref for o in exp.observations}) == len(exp.observations)
    assert exp.status is ExperimentStatus.running
    assert conclude(exp).verdict is ExperimentVerdict.inconclusive


def test_video_metric_collects_a_baseline_first():
    first = analysis(FailurePattern.grind_sticking, id="a0", day=START, speed=0.20)
    exp = design(first, None, [], at(START), "e")
    assert exp.metric == "sticking_velocity" and len(exp.observations) == 1
    exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": START})
    videos = [first] + [analysis(FailurePattern.grind_sticking, id=f"a{i}", day=START + timedelta(days=4 * i))
                        for i in range(1, 7)]
    other_load = analysis(FailurePattern.grind_sticking, id="x", day=START + timedelta(days=2), speed=0.5, load=140)
    exp = observe(exp, [], [*videos, other_load], [])
    arms = [o.arm for o in exp.observations]
    assert arms == ["baseline"] * 5 + ["intervention"] * 2
    assert "analysis:x" not in {o.source_ref for o in exp.observations}


def test_conclude_with_nothing():
    exp = design(analysis(FailurePattern.grind_sticking), None, [], at(START), "e")
    result = conclude(exp.model_copy(update={"observations": []}))
    assert result.verdict is ExperimentVerdict.inconclusive
    assert result.effect.value is None and result.probability_better is None


def test_a_long_break_during_the_test_gives_no_verdict():
    """Strength drops during a layoff, whatever the change did."""
    log = simulate(lambda d: 180, twice_weekly(8))
    exp = design_from(log).model_copy(update={"changes": [], "status": ExperimentStatus.running,
                                              "started_on": log[-1].start_time.date()})
    later = simulate(lambda d: 185, [59, 62, 66, 95, 98, 101])
    result = conclude(observe(exp, log + later, [], TEMPLATES))
    assert result.verdict is ExperimentVerdict.inconclusive and result.effect.value is None
    assert "29 days between two sessions" in result.explanation


def test_sessions_that_resemble_their_neighbours_rarely_fake_an_effect():
    """True effect zero, but good and bad spells last several sessions (lag-1 correlation 0.6)."""
    supported, days = 0, twice_weekly(12)
    for seed in range(150):
        rng, swing, true = np.random.default_rng([seed, 9]), 0.0, []
        for _ in days:
            swing = 0.6 * swing + 0.8 * rng.normal(0, 0.02)
            true.append(180 * (1 + swing))
        log = [workout(START + timedelta(days=d), [single(v)]) for d, v in zip(days, true, strict=True)]
        exp = design_from(log[:16]).model_copy(update={
            "changes": [], "status": ExperimentStatus.running, "started_on": log[15].start_time.date()})
        supported += conclude(observe(exp, log, [], TEMPLATES)).verdict is ExperimentVerdict.supported
    assert supported / 150 <= 0.12


def test_pound_lifters_get_a_weight_they_can_load():
    log = simulate(lambda d: 180, twice_weekly(8))
    now = at(log[-1].start_time.date())
    exp = design(analysis(FailurePattern.grind_sticking), progress_of(log), TEMPLATES, now, "e",
                 units=UnitSystem.imperial)
    pounds = exp.changes[0].sets[0].weight_kg / 0.45359237
    assert pounds == pytest.approx(round(pounds / 5) * 5) and pounds == pytest.approx(0.75 * 180 / 0.45359237, abs=8)


# ---------- what a test says ----------
def slowed_at(pattern, height, lift=Lift.squat):
    a = analysis(pattern, lift=lift)
    return a.model_copy(update={"reps": [a.reps[0].model_copy(update={
        "sticking_height": Measure(value=height, unit="%")})]})


def barbell(id, title):
    return ExerciseTemplate(id=id, title=title, type="weight_reps", equipment="barbell")


ALL = [barbell(*row) for row in (
    ("s", "Squat"), ("s1", "Pause Squat"), ("s2", "Front Squat"), ("s3", "Box Squat"),
    ("b", "Bench Press"), ("b1", "Pause Bench Press"), ("b2", "Bench Press - Close Grip"), ("b3", "Spoto Bench Press"),
    ("d", "Deadlift"), ("d1", "Pause Deadlift"), ("d2", "Deficit Deadlift"), ("d3", "Romanian Deadlift"))]
FILMED = [p for p in FailurePattern if p is not FailurePattern.inconclusive]
PLACES = ("at the bottom", "on your chest", "just off the floor", "of the way up", "the top")


@pytest.mark.parametrize("lift", Lift)
@pytest.mark.parametrize("pattern", FILMED)
@pytest.mark.parametrize("height", [8, 24, 39, 52, 88])
def test_reason_and_instruction_name_the_same_position(lift, pattern, height):
    for templates in (ALL, [t for t in ALL if "Pause" not in t.title], []):
        exp = design(slowed_at(pattern, height, lift), None, templates, at(START), "e")
        if exp is None:                         # nothing measured to test it with
            continue
        reason, how = exp.hypothesis, exp.intervention.instruction
        assert "presss" not in exp.question and "  " not in reason + how
        if "paused" in exp.intervention.label.lower():
            told = [p for p in PLACES if p in how]
            assert len(told) == 1 and (told[0] in reason or "slow part" in reason)
            assert all(told[0] in c.note for c in exp.changes)          # what the lifter reads in Hevy at the gym


def test_a_measured_sticking_point_says_where_to_pause():
    exp = design(slowed_at(FailurePattern.grind_sticking, 39.4), None, TEMPLATES, at(START), "e")
    assert "stop for one second at about 40% of the way up, where the bar slowed" in exp.intervention.instruction
    assert "The bar slowed at about 40% of the way up" in exp.hypothesis
    assert all("at about 40% of the way up" in c.note for c in exp.changes) and exp.changes
    assert "Set the safety bars first." in exp.intervention.instruction
    low = design(slowed_at(FailurePattern.grind_sticking, 9), None, TEMPLATES, at(START), "e").intervention.instruction
    unknown = design(analysis(FailurePattern.grind_sticking), None, TEMPLATES, at(START), "e")
    assert "at the bottom" in low and "at the bottom" in unknown.intervention.instruction
    assert "where the bar slowed" not in unknown.hypothesis + unknown.intervention.instruction


@pytest.mark.parametrize(("lift", "height", "title"), [
    (Lift.deadlift, 10, "Deficit Deadlift"), (Lift.deadlift, 50, "Romanian Deadlift"),
    (Lift.bench, 5, "Spoto Bench Press"), (Lift.bench, 45, "Bench Press - Close Grip")])
def test_an_alternative_exercise_has_to_train_the_part_that_was_slow(lift, height, title):
    options = [t for t in ALL if "Pause" not in t.title]
    exp = design(slowed_at(FailurePattern.grind_sticking, height, lift), None, options, at(START), "e")
    assert [c.title for c in exp.changes] == [title]


def test_a_test_says_when_the_finding_behind_it_is_not_settled():
    filmed = analysis(FailurePattern.grind_sticking)
    said = {}
    for settled in (True, False):
        a = filmed.model_copy(update={"failure": filmed.failure.model_copy(update={"settled": settled})})
        said[settled] = design(a, None, TEMPLATES, at(START), "e").hypothesis
    assert said[True].startswith("Your filmed set points to this: ")
    assert said[False].startswith("Your filmed set fits this best, without settling it: ")


def test_a_test_of_the_max_never_claims_to_show_the_cause():
    log = simulate(lambda d: 180, twice_weekly(8))
    filmed = design_from(log)
    assert filmed.metric == "e1rm" and "not that this reading of the video was right" in filmed.hypothesis
    stall = design(None, progress_of(simulate(lambda d: 180, twice_weekly(10), noise=0.01, seed=1)), TEMPLATES,
                   at(START + timedelta(days=70)), "e")
    assert "video" not in stall.hypothesis


@pytest.mark.parametrize(("days", "text"), [
    (range(0, 84, 7), "About 6 weeks at your logged pace of one squat session a week."),
    (twice_weekly(8), "About 3 weeks at your logged pace of 2 squat sessions a week."),
    (range(0, 140, 14), "About 12 weeks at your logged pace of one squat session every two weeks.")])
def test_the_length_of_a_test_follows_the_logged_pace(days, text):
    assert design_from(simulate(lambda d: 180, days)).takes == text


def test_the_length_counts_the_baseline_that_still_has_to_be_filmed():
    few = progress_of(simulate(lambda d: 180, [0, 3, 7, 10]))             # too short for a baseline from the log
    exp = design(analysis(FailurePattern.grind_sticking), few, TEMPLATES, at(START + timedelta(days=10)), "e")
    assert exp.metric == "sticking_velocity"
    assert exp.takes.startswith("About 4 weeks")
    assert "4 more filmed sessions before the change and 6 with it" in exp.takes
    assert design(analysis(FailurePattern.grind_sticking), None, TEMPLATES, at(START), "e").takes is None


def test_a_result_counts_the_sessions_it_shows():
    log = simulate(lambda d: 180, twice_weekly(8))
    exp = design_from(log)
    assert not any(ch.isdigit() for ch in exp.baseline.instruction)       # sessions join until the change begins
    later = simulate(lambda d: 181, twice_weekly(3, start=56))
    exp = observe(exp.model_copy(update={"changes": [], "status": ExperimentStatus.running,
                                         "started_on": log[-1].start_time.date()}), log + later, [], TEMPLATES)
    result = conclude(exp)
    assert f"{result.n_intervention} test sessions with {result.n_baseline} baseline sessions" in result.explanation
    assert "90% range" in result.explanation and "so far" not in result.explanation
