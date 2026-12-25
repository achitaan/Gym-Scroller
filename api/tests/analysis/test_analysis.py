"""All expected values come from the simulator's position function, never from the analysis itself."""
from __future__ import annotations

import re
import time
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pytest

import second_attempt
from second_attempt.analysis import analyse_set
from second_attempt.analysis.alignment import align
from second_attempt.analysis.comparison import about_height
from second_attempt.analysis.failure import TITLES, _verdict
from second_attempt.analysis.segmentation import segment
from second_attempt.analysis.signal import local_cubic
from second_attempt.analysis.trajectory import build_trajectory
from second_attempt.contracts import (
    AnalyseRequest,
    BarSample,
    FailureHypothesis,
    FailurePattern,
    Lift,
    LoggedSet,
    RepOutcome,
    SetAnalysis,
    SimilarSet,
    TrackedSet,
)
from tests.analysis.simulate import simulate_set

NOW = datetime(2026, 12, 25, tzinfo=UTC)
LIFTS = list(Lift)


def analyse(tracked, load=100.0, **kw) -> SetAnalysis:
    return analyse_set(AnalyseRequest(tracked=tracked, load_kg=load), id="a1", now=NOW, **kw)


def outcomes(analysis):
    return [r.outcome.value for r in analysis.reps]


# ---------- signal ----------
def test_local_cubic_reproduces_a_cubic_on_irregular_timestamps():
    t = np.sort(np.random.default_rng(0).uniform(0, 3, 120))
    grid = np.linspace(0.3, 2.7, 50)
    fit = local_cubic(t, (t**3 - 2 * t)[:, None], grid)
    np.testing.assert_allclose(fit.value[:, 0], grid**3 - 2 * grid, atol=1e-6)
    np.testing.assert_allclose(fit.velocity[:, 0], 3 * grid**2 - 2, atol=1e-5)
    np.testing.assert_allclose(fit.acceleration[:, 0], 6 * grid, atol=1e-3)


def test_height_is_up_positive_and_velocity_matches_truth():
    tracked, truth = simulate_set("squat", 3)
    tr = build_trajectory(tracked)
    error = np.array(tr.v_mps) - np.interp(tr.t, truth.t, truth.v_mps)
    assert np.sqrt(np.mean(error**2)) < 0.04
    assert np.ptp(tr.y_m) == pytest.approx(truth.reps[0].rom_m, abs=0.02)
    assert np.corrcoef(tr.y_m, np.interp(tr.t, truth.t, truth.y_m))[0, 1] > 0.999


def test_short_gap_is_interpolated_and_flagged():
    tracked, truth = simulate_set("bench", 2, gaps=[(1.2, 1.45)])
    tr = build_trajectory(tracked)
    t, seen = np.array(tr.t), np.array(tr.tracked)
    assert not seen[(t > 1.26) & (t < 1.40)].any() and seen[(t < 1.1) | (t > 1.6)].all()
    inside = (t > 1.2) & (t < 1.45)
    assert np.abs(np.array(tr.v_mps) - np.interp(t, truth.t, truth.v_mps))[inside].max() < 0.15


def test_tracker_jumps_and_dropped_frames_do_not_change_the_reps():
    tracked, truth = simulate_set("squat", 4)
    rng = np.random.default_rng(3)
    for f in tracked.frames:
        if rng.random() < 0.15:
            f.bar = BarSample(x=None, y=None, score=0)
        elif rng.random() < 0.02:
            f.bar.y -= 180
    result = analyse(tracked)
    assert outcomes(result) == ["completed"] * 4
    for rep, true in zip(result.reps, truth.reps, strict=True):
        assert rep.mean_velocity.value == pytest.approx(true.mean_velocity, rel=0.12)


# ---------- segmentation ----------
@pytest.mark.parametrize("lift", LIFTS)
@pytest.mark.parametrize("options", [
    dict(reps=5, walkout=True, rerack=True), dict(reps=1), dict(reps=3, pause_s=1.0), dict(reps=4, top_hold_s=0.0),
    dict(reps=3, double_dip=True), dict(reps=3, dip=0.95, velocities=[0.35, 0.28, 0.2]), dict(reps=3, fps=15),
    dict(reps=3, fps=60), dict(reps=3, fail_last=True, walkout=True), dict(reps=3, fail_last=True, fail_fraction=0.2),
    dict(reps=3, fail_last=True, fail_fraction=0.7), dict(reps=3, calibrated=False),
], ids=str)
def test_every_rep_is_found_with_its_outcome(lift, options):
    tracked, truth = simulate_set(lift, **options)
    windows = segment(build_trajectory(tracked), lift)
    assert [w.outcome.value for w in windows] == [r.outcome for r in truth.reps]
    t = build_trajectory(tracked).t
    for w, true in zip(windows, truth.reps, strict=True):
        assert t[w.concentric[0]] == pytest.approx(true.concentric[0], abs=0.2)
        assert t[w.concentric[1]] == pytest.approx(true.concentric[1], abs=0.25)


@pytest.mark.parametrize("lift", LIFTS)
@pytest.mark.parametrize("calibrated", [True, False])
def test_noise_only_has_no_reps(lift, calibrated):
    tracked, _ = simulate_set(lift, 0, noise_px=3.0, calibrated=calibrated)
    tracked.frames = [f.model_copy(update={"t": f.t + k * 1.6}) for k in range(5) for f in tracked.frames]
    result = analyse(tracked)
    assert result.reps == []
    assert {i.code: i.severity for i in result.issues}["no_reps"] == "blocking"
    assert result.failure.hypotheses[0].pattern == FailurePattern.inconclusive


def test_walkout_alone_is_not_a_rep():
    assert analyse(simulate_set("squat", 0, walkout=True, rerack=True)[0]).reps == []


@pytest.mark.parametrize("lift", LIFTS)
def test_miss_just_short_of_lockout_is_not_called_completed_or_failed(lift):
    result = analyse(simulate_set(lift, 3, fail_last=True, fail_fraction=0.89)[0])
    assert outcomes(result) == ["completed", "completed", "uncertain"]
    assert "may have been missed" in result.failure.summary


def test_lone_short_pull_stays_uncertain():
    assert outcomes(analyse(simulate_set("deadlift", 1, fail_last=True)[0])) == ["uncertain"]


def test_clip_that_ends_mid_rep_is_uncertain_and_unmeasured():
    tracked, truth = simulate_set("squat", 2)
    start, end = truth.reps[1].concentric
    tracked.frames = [f for f in tracked.frames if f.t < start + 0.5 * (end - start)]
    last = analyse(tracked).reps[-1]
    assert last.outcome == RepOutcome.uncertain
    assert last.mean_velocity.value is None and last.mean_velocity.reason


@pytest.mark.parametrize("lift", LIFTS)
def test_long_gap_is_never_bridged_into_velocity(lift):
    tracked, truth = simulate_set(lift, 3)
    start, end = truth.reps[1].concentric
    tracked, truth = simulate_set(lift, 3, gaps=[(start + 0.2, end - 0.1)])
    result = analyse(tracked)
    for rep in result.reps:
        overlaps = rep.concentric.start_s < end and rep.concentric.end_s > start
        assert not overlaps or rep.mean_velocity.value is None


@pytest.mark.parametrize("lift", LIFTS)
def test_gap_over_a_moving_bar_is_never_silent(lift):
    _, truth = simulate_set(lift, 4)
    start, end = truth.reps[1].concentric
    for at in np.linspace(start, end, 6):
        result = analyse(simulate_set(lift, 4, gaps=[(at - 0.3, at + 0.3)])[0])
        hidden = [i for i in result.issues if i.code == "rep_hidden"]
        assert len(hidden) == 1 and hidden[0].severity == "warn"
        told = [float(x) for x in re.findall(r"\d+\.\d", hidden[0].message)]
        assert told == pytest.approx([at - 0.3, at + 0.3], abs=0.15)
        assert "failed" not in outcomes(result)          # every rep of this set was made


def test_hidden_first_or_last_rep_withholds_velocity_loss_and_a_middle_one_widens_it():
    _, truth = simulate_set("bench", 5)
    clean = analyse(simulate_set("bench", 5)[0]).metrics.velocity_loss
    for index in (0, 4):
        loss = analyse(simulate_set("bench", 5, gaps=[truth.reps[index].concentric])[0]).metrics.velocity_loss
        assert loss.value is None and "out of view" in loss.reason
    middle = analyse(simulate_set("bench", 5, gaps=[truth.reps[2].concentric])[0]).metrics.velocity_loss
    assert middle.sigma > clean.sigma and middle.confidence < clean.confidence and middle.reason


def test_short_gap_while_the_bar_rests_is_not_reported_as_a_hidden_rep():
    _, truth = simulate_set("deadlift", 2)
    rest = truth.reps[0].concentric[1] + 0.4
    result = analyse(simulate_set("deadlift", 2, gaps=[(rest - 0.25, rest + 0.25)])[0])
    assert "rep_hidden" not in {i.code for i in result.issues} and outcomes(result) == ["completed"] * 2


# ---------- measurements ----------
@pytest.mark.parametrize("lift", LIFTS)
def test_measurements_match_truth(lift):
    tracked, truth = simulate_set(lift, 4, noise_px=0.7, pause_s=0.8, seed=5)
    result = analyse(tracked)
    for rep, true in zip(result.reps, truth.reps, strict=True):
        assert rep.mean_velocity.value == pytest.approx(true.mean_velocity, abs=3 * rep.mean_velocity.sigma)
        assert rep.mean_velocity.sigma < 0.05 * true.mean_velocity + 0.01
        assert rep.rom.value == pytest.approx(true.rom_m, abs=0.02)
        assert rep.sticking_velocity.value == pytest.approx(true.sticking_velocity, abs=0.08)
        assert rep.sticking_height.value == pytest.approx(true.sticking_height_pct, abs=8)
        assert rep.path_deviation.value == pytest.approx(true.path_deviation_m, abs=0.012)
        if lift == Lift.squat:
            assert rep.depth.value == pytest.approx(true.depth_m, abs=0.03)
        if lift == Lift.deadlift:
            assert rep.pause_duration.value is None
        else:
            assert rep.pause_duration.value == pytest.approx(true.pause_s, abs=0.15)
    speeds = [r.mean_velocity for r in truth.reps]
    loss = result.metrics.velocity_loss
    assert loss.sigma < 9
    assert loss.value == pytest.approx(100 * (max(speeds) - speeds[-1]) / max(speeds), abs=2.5 * loss.sigma)
    assert result.metrics.rom_variability.value < 2


def test_two_sigma_intervals_cover_the_truth():
    """Coverage over seeds, noise levels, tempos and scale errors. Nominal is 95 %."""
    inside: dict[str, list[bool]] = {}

    def check(name, measure, true):
        if measure.value is not None and true is not None:
            inside.setdefault(name, []).append(abs(measure.value - true) <= 2 * measure.sigma)

    for seed in range(45):
        rng = np.random.default_rng(1000 + seed)
        tracked, truth = simulate_set(
            LIFTS[seed % 3], 4, fail_last=seed % 2 == 0, seed=seed, noise_px=float(rng.uniform(0.3, 2)),
            scale_error=float(rng.normal(0, 0.02)), sigma_rel=0.02, first_velocity=float(rng.uniform(0.25, 0.6)),
            velocity_decay=0.12, pause_s=0.5 * (seed % 3), pose=False)
        result = analyse(tracked)
        assert outcomes(result) == [r.outcome for r in truth.reps]
        for rep, true in zip(result.reps, truth.reps, strict=True):
            check("mean_velocity", rep.mean_velocity, true.mean_velocity)
            check("peak_velocity", rep.peak_velocity, true.peak_velocity)
            check("rom", rep.rom, true.rom_m)
            check("sticking_velocity", rep.sticking_velocity, true.sticking_velocity)
            check("sticking_height", rep.sticking_height, true.sticking_height_pct)
            check("path_deviation", rep.path_deviation, true.path_deviation_m)
            check("concentric_duration", rep.concentric_duration, true.concentric[1] - true.concentric[0])
        speeds = [r.mean_velocity for r in truth.reps if r.outcome == "completed"]
        check("velocity_loss", result.metrics.velocity_loss, 100 * (max(speeds) - speeds[-1]) / max(speeds))
    shares = {name: float(np.mean(hits)) for name, hits in inside.items()}
    assert len(shares) == 8
    assert all(share >= 0.85 for share in shares.values()), shares


@pytest.mark.parametrize("noise_px", [2.0, 4.0, 8.0])
def test_uncertainty_keeps_up_with_noise_and_no_rep_is_invented(noise_px):
    hits = []
    for seed in range(36):
        rng = np.random.default_rng(500 + seed)
        tracked, truth = simulate_set(LIFTS[seed % 3], 4, noise_px=noise_px, seed=seed, pose=False,
                                      first_velocity=float(rng.uniform(0.25, 0.6)), pause_s=0.6 * (seed % 2))
        result = analyse(tracked)
        assert len(result.reps) == 4
        hits += [abs(rep.mean_velocity.value - true.mean_velocity) <= 2 * rep.mean_velocity.sigma
                 for rep, true in zip(result.reps, truth.reps, strict=True)]
        assert ("noisy_track" in {i.code for i in result.issues}) or noise_px < 8
    assert np.mean(hits) >= 0.88


def test_uncalibrated_clip_has_no_metric_numbers_but_keeps_ratios():
    tracked, truth = simulate_set("squat", 3, calibrated=False)
    result = analyse(tracked)
    tr = result.trajectory
    assert tr.y_m is tr.x_m is tr.v_mps is tr.v_sigma_mps is tr.a_mps2 is None and tr.y_px
    for rep in result.reps:
        for m in (rep.mean_velocity, rep.peak_velocity, rep.rom, rep.sticking_velocity, rep.path_deviation, rep.depth):
            assert m.value is None and m.reason
        assert rep.sticking_height.value == pytest.approx(truth.reps[0].sticking_height_pct, abs=10)
    assert result.metrics.best_mean_velocity.value is None
    speeds = [r.mean_velocity for r in truth.reps]
    assert result.metrics.velocity_loss.value == pytest.approx(100 * (1 - speeds[-1] / speeds[0]), abs=6)
    assert set(result.comparison.reference_velocity) == {None}


def test_rep_without_a_dip_has_no_sticking_point():
    for rep in analyse(simulate_set("bench", 2, dip=0.0, noise_px=0.5)[0]).reps:
        assert rep.sticking_velocity.value is None and "sticking" in rep.sticking_velocity.reason


def test_failed_rep_reports_where_the_bar_stopped():
    rep = analyse(simulate_set("bench", 3, fail_last=True, fail_fraction=0.55)[0]).reps[-1]
    assert rep.sticking_height.value == pytest.approx(55, abs=5)
    assert rep.sticking_velocity.value == pytest.approx(0, abs=0.06)


def test_hidden_joints_give_no_angles_or_depth():
    tracked, _ = simulate_set("squat", 2)
    for f in tracked.frames:
        for p in f.pose:
            p.score = 0.1
    for rep in analyse(tracked).reps:
        assert rep.depth.value is None
        assert all(m.value is None for m in rep.angles_at_sticking.values())


# ---------- comparison ----------
def cheapest_by_trying_everything(a, b):
    """Every allowed path, one by one."""
    def total(i, j):
        here = abs(a[i] - b[j])
        if i == j == 0:
            return here
        return here + min(total(p, q) for p, q in ((i - 1, j - 1), (i - 1, j), (i, j - 1)) if p >= 0 and q >= 0)
    return total(len(a) - 1, len(b) - 1)


def test_alignment_finds_the_cheapest_match():
    rng = np.random.default_rng(3)
    for rows, columns in ((5, 5), (4, 6), (6, 3), (1, 4)):
        a, b = rng.normal(size=rows), rng.normal(size=columns)
        distance, pairs = align(a, b, 10)
        assert sum(abs(a[i] - b[j]) for i, j in pairs) == pytest.approx(cheapest_by_trying_everything(a, b))
        assert distance == pytest.approx(cheapest_by_trying_everything(a, b) / len(pairs))
        assert pairs[0] == (0, 0) and pairs[-1] == (rows - 1, columns - 1)
        assert all((q - p, s - r) in {(1, 1), (1, 0), (0, 1)} for (p, r), (q, s) in zip(pairs, pairs[1:], strict=False))


def test_alignment_of_equal_and_shifted_curves():
    a = np.sin(np.linspace(0, np.pi, 101))
    distance, path = align(a, a, 15)
    assert distance == 0 and path == [(i, i) for i in range(101)]
    shifted = np.interp(np.arange(101) - 6, np.arange(101), a)
    distance, path = align(a, shifted, 15)
    assert distance < 0.3 * np.abs(a - shifted).mean()
    assert max(abs(i - j) for i, j in path) <= 15
    assert path[0] == (0, 0) and path[-1] == (100, 100)


def test_divergence_is_found_where_the_reps_part():
    """Both reps share one profile up to the dip; only the depth of the dip differs."""
    tracked, _ = simulate_set("squat", 2, velocities=[0.5, 0.5], dip=0.1, noise_px=0.3)
    deep, truth = simulate_set("squat", 1, velocities=[0.33], dip=0.9, noise_px=0.3)
    result = analyse(deep, reference=analyse(tracked))
    assert result.comparison.subject_rep == 1
    assert "25 Dec 2026" in result.comparison.reference_label
    assert result.comparison.diverges_at.value < truth.reps[0].sticking_height_pct


def test_equal_reps_do_not_diverge():
    found = [analyse(simulate_set("squat", 2, velocities=[0.45, 0.45], seed=s, pose=False)[0]).comparison.diverges_at
             for s in range(10)]
    assert sum(m.value is None for m in found) >= 8


def test_single_rep_without_reference_has_no_comparison():
    assert analyse(simulate_set("squat", 1)[0]).comparison is None


# ---------- failure ----------
def ranking(analysis):
    return [h.pattern for h in analysis.failure.hypotheses]


def test_fatigue_wins_when_speed_decays_without_a_dip():
    tracked, _ = simulate_set("squat", 6, dip=0.0, velocity_decay=0.12)
    assert ranking(analyse(tracked))[0] == FailurePattern.fatigue_decay


def test_sticking_wins_when_one_rep_stalls():
    result = analyse(simulate_set("bench", 2, fail_last=True)[0])
    assert ranking(result)[0] == FailurePattern.grind_sticking
    assert "failed at about" in result.failure.summary


def test_drift_is_reported_only_when_it_grows():
    steady = analyse(simulate_set("deadlift", 3, drift_growth_m=0.0)[0])
    growing = analyse(simulate_set("deadlift", 3, dip=0.2, velocity_decay=0.06, drift_growth_m=0.03)[0])
    assert FailurePattern.bar_drift not in ranking(steady)
    assert ranking(growing)[0] == FailurePattern.bar_drift


def test_completed_easy_set_does_not_claim_failure():
    result = analyse(simulate_set("squat", 3, dip=0.2, velocity_decay=0.01)[0])
    assert ranking(result)[0] == FailurePattern.inconclusive
    assert result.failure.summary.startswith("No rep failed.")


def test_blocking_quality_forces_inconclusive():
    tracked, truth = simulate_set("squat", 3, fail_last=True)
    rng = np.random.default_rng(0)
    for f in tracked.frames:
        if rng.random() < 0.5:
            f.bar = BarSample(x=None, y=None, score=0)
    result = analyse(tracked)
    assert "blocking" in {i.severity for i in result.issues}
    assert ranking(result)[0] == FailurePattern.inconclusive


def test_load_jump_uses_the_log_and_cites_the_workout():
    logged = SimilarSet(workout_id="w9", workout_title="Bench", day=date(2026, 12, 1), exercise_title="Bench Press",
                        set=LoggedSet(index=0, weight_kg=90, reps=3), similarity=0.9, why="close load")
    result = analyse(simulate_set("bench", 1, fail_last=True)[0], load=100.0, history=[logged])
    jump = next(h for h in result.failure.hypotheses if h.pattern == FailurePattern.load_jump)
    assert jump.evidence[0].source == "hevy" and jump.evidence[0].ref == "workout:w9"
    assert "11%" in jump.evidence[0].text


@pytest.mark.parametrize("lift", LIFTS)
def test_likelihoods_are_shares_and_evidence_is_present(lift):
    hypotheses = analyse(simulate_set(lift, 4, fail_last=True)[0]).failure.hypotheses
    assert sum(h.likelihood for h in hypotheses) == pytest.approx(1, abs=0.01)
    assert all(h.evidence for h in hypotheses)
    assert [h.likelihood for h in hypotheses] == sorted((h.likelihood for h in hypotheses), reverse=True)


def against(analysis, pattern):
    return " ".join(e.text for h in analysis.failure.hypotheses if h.pattern == pattern for e in h.counter_evidence)


def test_demo_set_says_what_speaks_against_its_leading_explanation():
    result = analyse(demo_set())
    texts = against(result, FailurePattern.grind_sticking)
    assert ranking(result)[0] == FailurePattern.grind_sticking
    assert "Rep 4 was already slower than rep 1 at 3% of the way up, long before the sticking point." in texts
    assert "Rep 1 was slowest at the same height and still passed, at 0.42 m/s." in texts
    assert "0.45, 0.39, 0.34 m/s" in texts
    assert "speaks against the leading explanation" in next(
        h for h in result.failure.hypotheses if h.pattern == FailurePattern.inconclusive).evidence[0].text
    for h in result.failure.hypotheses:
        assert not {e.text for e in h.evidence} & {e.text for e in h.counter_evidence}


def test_a_miss_that_keeps_pace_until_it_stops_speaks_for_a_position_and_against_fatigue():
    sudden = analyse(simulate_set("squat", 4, fail_last=True, sudden_miss=True, velocities=[0.45, 0.4, 0.37, 0.45],
                                  dip=0.6, fail_fraction=0.5, noise_px=0.5)[0])
    slow = analyse(simulate_set("squat", 4, fail_last=True, velocity_decay=0.12, fail_fraction=0.5, noise_px=0.5)[0])
    assert "already slower" not in against(sudden, FailurePattern.grind_sticking)
    assert "was not clearly slower than rep 1 until" in against(sudden, FailurePattern.fatigue_decay)
    assert "already slower" in against(slow, FailurePattern.grind_sticking)
    assert against(slow, FailurePattern.fatigue_decay) == ""

    def support(analysis, pattern):
        return next(h.likelihood for h in analysis.failure.hypotheses if h.pattern == pattern)

    assert support(sudden, FailurePattern.grind_sticking) > support(slow, FailurePattern.grind_sticking)


def test_a_slow_start_is_not_held_against_a_sticking_point_right_out_of_the_bottom():
    low = analyse(simulate_set("squat", 3, fail_last=True, fail_fraction=0.15, noise_px=0.5)[0])
    assert low.reps[-1].sticking_height.value < 20
    assert "already slower" not in against(low, FailurePattern.grind_sticking)


def test_a_bar_path_that_changed_after_the_slowdown_is_not_blamed_first():
    drifting = dict(dip=0.2, velocities=[0.45, 0.44, 0.43], drift_m=0.0, drift_growth_m=0.02, noise_px=0.5)
    late = analyse(simulate_set("squat", 3, **drifting, fail_last=True)[0])
    assert "The slowdown came first." in against(late, FailurePattern.bar_drift)
    assert "back within 1.5 cm" in against(late, FailurePattern.bar_drift)
    stayed = analyse(simulate_set("squat", 3, **drifting, fail_last=True, sudden_miss=True)[0])
    assert "back within" not in against(stayed, FailurePattern.bar_drift)


def test_reps_made_at_this_load_speak_against_the_load():
    logged = SimilarSet(workout_id="w9", workout_title="Bench", day=date(2026, 12, 1), exercise_title="Bench Press",
                        set=LoggedSet(index=0, weight_kg=90, reps=3), similarity=0.9, why="close load")
    fourth = analyse(simulate_set("bench", 4, fail_last=True)[0], load=100.0, history=[logged])
    assert "You made 3 reps with this load before the miss" in against(fourth, FailurePattern.load_jump)
    first = analyse(simulate_set("bench", 1, fail_last=True)[0], load=100.0, history=[logged])
    assert against(first, FailurePattern.load_jump) == ""


def test_a_reference_from_another_day_is_no_counter_evidence():
    """It may have been lighter, and a heavier bar is slower from the start whatever stopped it."""
    reference = analyse(simulate_set("squat", 2, velocities=[0.6, 0.6])[0], load=80.0)
    lone = analyse(simulate_set("squat", 1, fail_last=False, velocities=[0.25], dip=0.8)[0], reference=reference)
    assert lone.comparison.diverges_at.value < 10
    assert "already slower" not in against(lone, FailurePattern.grind_sticking)


# ---------- settled or not ----------
def shares(**likelihoods):
    """Hypotheses as the ranking hands them over, best first."""
    made = [FailureHypothesis(pattern=p, title=TITLES[p], explanation="", likelihood=x, evidence=[])
            for p, x in ((FailurePattern(name), x) for name, x in likelihoods.items())]
    return sorted(made, key=lambda h: -h.likelihood)


@pytest.mark.parametrize(("likelihoods", "failed", "settled", "runner_up", "why"), [
    (dict(bar_drift=0.6, inconclusive=0.3), False, True, None, None),
    (dict(bar_drift=0.6, inconclusive=0.2, fatigue_decay=0.2), True, True, None, None),
    (dict(bar_drift=0.5, fatigue_decay=0.26, inconclusive=0.24), False, False, "fatigue_decay",
     "it could also be that you slowed down over the set."),
    (dict(bar_drift=0.4, inconclusive=0.35, fatigue_decay=0.25), False, False, "fatigue_decay",
     "it could also be that you slowed down over the set."),
    (dict(bar_drift=0.6, inconclusive=0.4), False, False, None, "this clip alone leaves too much open."),
    (dict(grind_sticking=0.7, inconclusive=0.3), False, True, None, None),
    (dict(grind_sticking=0.76, inconclusive=0.2, fatigue_decay=0.04), True, False, None,
     "every missed rep stops somewhere, and that place alone does not show why."),
    (dict(grind_sticking=0.45, load_jump=0.3, inconclusive=0.25), True, False, "load_jump",
     "it could also be that the load was a big jump."),
    (dict(inconclusive=0.6, fatigue_decay=0.4), True, False, None, None),
])
def test_when_an_explanation_is_settled(likelihoods, failed, settled, runner_up, why):
    assert _verdict(shares(**likelihoods), failed) == (
        settled, runner_up, f"The cause is not settled: {why}" if why else None)


def test_the_summary_says_that_a_finding_is_open():
    found = analyse(demo_set()).failure
    assert (found.settled, found.runner_up) == (False, FailurePattern.fatigue_decay)
    assert found.open_because == "The cause is not settled: it could also be that you slowed down over the set."
    assert found.open_because in found.summary
    drifting = simulate_set("squat", 5, velocity_decay=0.05, drift_growth_m=0.02, noise_px=0.5)[0]
    clear = analyse(drifting).failure
    assert clear.hypotheses[0].pattern == FailurePattern.bar_drift
    assert clear.settled and clear.runner_up is clear.open_because is None and "not settled" not in clear.summary
    whole = simulate_set("squat", 1)[0]
    empty = analyse(whole.model_copy(update={"frames": whole.frames[:20]}))
    assert empty.reps == [] and not empty.failure.settled and empty.failure.open_because is None


def test_sets_stored_before_the_verdict_still_load_and_claim_nothing():
    old = analyse(demo_set()).model_dump(mode="json")
    for name in ("settled", "runner_up", "open_because"):
        del old["failure"][name]
    assert SetAnalysis.model_validate(old).failure.settled is False


def test_every_text_about_the_slowest_point_names_the_same_height():
    result = analyse(demo_set())
    lead = result.failure.hypotheses[0]
    assert result.reps[-1].sticking_height.value == pytest.approx(39.4, abs=0.2)
    for text in (result.failure.summary, lead.explanation, lead.evidence[0].text, result.comparison.summary):
        assert "at about 40%" in text and "39" not in text
    assert lead.evidence[0].value.value == pytest.approx(39.4, abs=0.2)         # the measurement itself is not rounded
    assert [about_height(x) for x in (0.4, 2.6, 12.4, 12.5, 39.4, 52.6, 99)] == [
        "about 5%", "about 5%", "about 10%", "about 15%", "about 40%", "about 55%", "about 95%"]


# ---------- quality ----------
def codes(analysis):
    return {i.code for i in analysis.issues}


@pytest.mark.parametrize("lift", LIFTS)
def test_clean_side_view_has_no_issues(lift):
    assert codes(analyse(simulate_set(lift, 3)[0])) == set()


@pytest.mark.parametrize("lift", LIFTS)
def test_moving_camera_is_noticed(lift):
    assert "camera_motion" in codes(analyse(simulate_set(lift, 3, camera_drift_px=120)[0]))


def test_front_view_missing_scale_and_missing_pose_are_noticed():
    front, _ = simulate_set("squat", 2)
    for f in front.frames:
        f.pose[11].x += 60
        f.pose[12].x -= 60
    assert "off_axis" in codes(analyse(front))
    assert codes(analyse(simulate_set("squat", 2, calibrated=False, pose=False)[0])) == {"no_scale", "no_pose"}


# ---------- reconstruction ----------
def test_reconstruction_moves_the_body_and_keeps_the_feet_planted():
    tracked, truth = simulate_set("squat", 2)
    scene = analyse(tracked).reconstruction
    joints = np.array([f.joints for f in scene.frames])
    ankles, hips = joints[:, 27:29].mean(1), joints[:, 23:25].mean(1)
    assert np.ptp(ankles, axis=0).max() < 1e-3
    assert np.ptp(hips[:, 1]) == pytest.approx(0.42 * (1 - np.cos(np.radians(95))) + 0.42 * (1 - np.cos(np.pi / 6)),
                                              abs=0.06)
    assert joints[:, 0, 1].mean() > hips[:, 1].mean() > ankles[:, 1].mean()
    bar = np.array([f.bar for f in scene.frames])
    true_height = np.interp([f.t for f in scene.frames], truth.t, truth.y_m)
    assert np.corrcoef(bar[:, 1], true_height)[0, 1] > 0.99
    assert np.ptp(bar[:, 1]) == pytest.approx(0.6, abs=0.05)


def test_reconstruction_needs_a_pose_in_half_of_the_frames():
    tracked, _ = simulate_set("squat", 2)
    for f in tracked.frames[: int(0.6 * len(tracked.frames))]:
        f.pose = f.world = None
    assert analyse(tracked).reconstruction is None


# ---------- pose at a lower rate than the bar ----------
def at_ten_hertz(tracked):
    thin = tracked.model_copy(deep=True)
    for k, f in enumerate(thin.frames):
        if k % 3:
            f.pose = f.world = None
    return thin


def demo_set():
    folder = Path(second_attempt.__file__).parent / "demo"
    return TrackedSet.model_validate_json((folder / "tracked_demo.json").read_text())


@pytest.mark.parametrize("source", [*LIFTS, "demo"])
def test_ten_poses_per_second_are_enough(source):
    tracked = demo_set() if source == "demo" else simulate_set(source, 3)[0]
    full, thin = analyse(tracked), analyse(at_ten_hertz(tracked))
    assert not codes(thin) & {"no_pose", "camera_motion", "off_axis", "scale_implausible"}
    assert len(full.reps) == len(thin.reps) > 0
    for a, b in zip(full.reps, thin.reps, strict=True):
        if a.depth.value is not None:
            assert b.depth.value == pytest.approx(a.depth.value, abs=0.03)
        assert a.angles_at_sticking.keys() == b.angles_at_sticking.keys()
        for name in ("knee", "hip", "torso"):
            if name in a.angles_at_sticking:
                assert b.angles_at_sticking[name].value == pytest.approx(a.angles_at_sticking[name].value, abs=6)
    assert len(thin.reconstruction.frames) == len(full.reconstruction.frames)
    assert all(f.joints[0] is not None for f in thin.reconstruction.frames)
    apart = np.array([f.joints for f in full.reconstruction.frames]) - [f.joints for f in thin.reconstruction.frames]
    assert np.median(np.linalg.norm(apart, axis=2)) < 0.03


def test_ten_hertz_depth_matches_truth():
    for seed in range(5):
        tracked, truth = simulate_set("squat", 3, seed=seed)
        for rep, true in zip(analyse(at_ten_hertz(tracked)).reps, truth.reps, strict=True):
            assert rep.depth.value == pytest.approx(true.depth_m, abs=2 * rep.depth.sigma)


def test_ten_hertz_still_notices_a_moving_camera_in_five_seconds():
    tracked, _ = simulate_set("squat", 1, camera_drift_px=120)
    tracked.frames = [f for f in tracked.frames if f.t <= 5]
    assert "camera_motion" in codes(analyse(at_ten_hertz(tracked)))


@pytest.mark.parametrize("thin", [True, False])
def test_a_second_without_pose_is_not_bridged(thin):
    tracked, _ = simulate_set("squat", 3)
    rep = analyse(tracked).reps[1]
    height = rep.sticking_height.value / 100
    moment = rep.concentric.start_s + 0.45 * (rep.concentric.end_s - rep.concentric.start_s)
    assert 0.2 < height < 0.6
    tracked = at_ten_hertz(tracked) if thin else tracked
    for f in tracked.frames:
        if abs(f.t - moment) <= 0.5:
            f.pose = f.world = None
    result = analyse(tracked)
    angles = result.reps[1].angles_at_sticking
    assert set(angles) == {"knee", "hip", "elbow", "torso"}
    assert all(m.value is None and m.reason for m in angles.values())
    assert all(m.value is not None for m in result.reps[0].angles_at_sticking.values())
    assert any(f.joints[0] is None for f in result.reconstruction.frames if abs(f.t - moment) < 0.3)
    assert result.reconstruction.frames[0].joints[0] is not None


# ---------- facade ----------
@pytest.mark.parametrize("count", [0, 1, 5])
def test_degenerate_clips_do_not_crash(count):
    tracked, _ = simulate_set("squat", 1)
    tracked.frames = tracked.frames[:count]
    assert analyse(tracked).reps == []


def test_result_survives_json_and_a_minute_of_video_takes_under_a_second():
    tracked, _ = simulate_set("squat", 12)
    tracked.frames = tracked.frames[:1800]
    start = time.process_time()          # CPU time, so a busy machine cannot fail or a fast one hide a slowdown
    result = analyse(tracked)
    assert time.process_time() - start < 1.0
    assert len(result.reconstruction.frames) <= 600
    assert SetAnalysis.model_validate_json(result.model_dump_json()) == result
