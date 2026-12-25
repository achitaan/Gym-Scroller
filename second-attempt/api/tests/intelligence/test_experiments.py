from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from second_attempt.contracts import (
    ExperimentStatus,
    ExperimentVerdict,
    FailurePattern,
    Lift,
    LoggedExercise,
    LoggedSet,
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
