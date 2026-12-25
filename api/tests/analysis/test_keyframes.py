"""Awkward real sets, built with ``keyframes.py``. Every expected number is a leg of the scripted motion."""
from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from second_attempt.analysis import analyse_set
from second_attempt.analysis.quality import find_issues
from second_attempt.analysis.trajectory import build_trajectory
from second_attempt.contracts import AnalyseRequest, FailurePattern, SetAnalysis
from tests.analysis.keyframes import DROP, GRIND, TWO_DIPS, Leg, Motion
from tests.analysis.simulate import simulate_set


def analyse(tracked) -> SetAnalysis:
    return analyse_set(AnalyseRequest(tracked=tracked, load_kg=100.0), id="k1", now=datetime(2026, 12, 25, tzinfo=UTC))


def press(m: Motion, rom: float, speeds, *, lower_s=1.2, pause_s=0.0, top_s=0.6, keys=GRIND) -> list[Leg]:
    legs = []
    for speed in speeds:
        m.leg(-rom, lower_s)
        m.hold(pause_s)
        legs.append(m.leg(rom, rom / speed, keys))
        m.hold(top_s)
    return legs


def pull(m: Motion, speeds, land) -> list[Leg]:
    legs = []
    for speed in speeds:
        legs.append(m.leg(0.5, 0.5 / speed, GRIND))
        m.hold(0.6)
        land(m)
    return legs


def check(result: SetAnalysis, legs: list[Leg], outcomes: list[str] | None = None) -> None:
    assert [r.outcome.value for r in result.reps] == (outcomes or ["completed"] * len(legs))
    for rep, leg in zip(result.reps, legs, strict=True):
        assert rep.concentric.start_s == pytest.approx(leg.start, abs=0.12)
        assert rep.concentric.end_s == pytest.approx(leg.end, abs=0.15)
        assert rep.rom.value == pytest.approx(leg.dy, abs=0.02)
        assert rep.mean_velocity.value == pytest.approx(leg.mean, abs=0.02 + 2 * rep.mean_velocity.sigma)
        assert rep.peak_velocity.value == pytest.approx(leg.peak, rel=0.12, abs=0.03)
        if leg.slowest_pct is not None:
            assert rep.sticking_height.value == pytest.approx(leg.slowest_pct, abs=5)


@pytest.mark.parametrize(("lower_s", "pause_s", "top_s"), [(0.7, 0.0, 0.0), (1.2, 1.2, 0.6)],
                         ids=["touch and go", "paused"])
def test_bench_tempos(lower_s, pause_s, top_s):
    m = Motion(1.0)
    m.hold(0.8)
    legs = press(m, 0.35, [0.5, 0.42, 0.35], lower_s=lower_s, pause_s=pause_s, top_s=top_s)
    m.hold(0.6)
    result = analyse(m.film("bench"))
    check(result, legs)
    for rep in result.reps:
        assert rep.pause_duration.value == pytest.approx(pause_s, abs=0.15)


def test_twelve_reps_with_fatigue():
    m = Motion(1.4)
    m.hold(0.8)
    legs = press(m, 0.6, np.linspace(0.6, 0.25, 12))
    result = analyse(m.film("squat"))
    check(result, legs)
    loss = result.metrics.velocity_loss
    assert loss.value == pytest.approx(100 * (0.6 - 0.25) / 0.6, abs=2 * loss.sigma)
    assert result.failure.hypotheses[0].pattern == FailurePattern.fatigue_decay


def test_grinder_with_two_sticking_points_reports_both():
    m = Motion(1.4)
    m.hold(0.8)
    legs = press(m, 0.6, [0.30, 0.10], keys=TWO_DIPS)       # slow at 36 % and again at 72 % of the way
    result = analyse(m.film("squat"))
    check(result, legs)
    case = next(h for h in result.failure.hypotheses if h.pattern == FailurePattern.grind_sticking)
    assert "slows down twice" in case.explanation and any("again at about 7" in e.text for e in case.evidence)


@pytest.mark.parametrize("height", [0.05, 0.10])
def test_double_bounce_out_of_the_hole_is_one_made_rep(height):
    m = Motion(1.4)
    m.hold(1)
    legs = []
    for speed in (0.5, 0.42):
        m.leg(-0.6, 1.3)
        m.leg(height, 0.3)
        m.leg(-height, 0.3)
        legs.append(m.leg(0.6, 0.6 / speed, GRIND))
        m.hold(0.7)
    check(analyse(m.film("squat")), legs)


def test_double_bounce_and_then_a_miss_is_a_miss_where_the_bar_stopped():
    m = Motion(1.4)
    m.hold(1)
    legs = press(m, 0.6, [0.45])
    m.leg(-0.6, 1.3)
    m.leg(0.08, 0.25)
    m.leg(-0.08, 0.25)
    legs.append(m.leg(0.3, 1.2))
    m.leg(-0.3, 0.6)
    m.hold(0.7)
    result = analyse(m.film("squat"))
    check(result, legs, ["completed", "failed"])
    assert result.reps[1].sticking_height.value == pytest.approx(50, abs=5)


@pytest.mark.parametrize(("lift_out", "settle"), [(0.10, 0.04), (0.14, 0.10)])
@pytest.mark.parametrize("calibrated", [True, False])
def test_unrack_and_rerack_do_not_leak_into_the_reps(lift_out, settle, calibrated):
    m = Motion(1.0)
    m.hold(1)
    m.leg(lift_out, 0.5)
    m.leg(-settle, 0.8, shift=0.25)
    m.hold(0.8)
    legs = press(m, 0.35, [0.40, 0.30], pause_s=0.5, top_s=0.4)
    m.leg(settle, 0.8, shift=-0.25)
    m.leg(-lift_out, 0.5)
    m.hold(1)
    result = analyse(m.film("bench", calibrated=calibrated))
    assert [r.outcome.value for r in result.reps] == ["completed"] * 2
    assert result.metrics.velocity_loss.value == pytest.approx(25, abs=8)
    assert FailurePattern.bar_drift not in [h.pattern for h in result.failure.hypotheses]
    for rep in result.reps:
        assert rep.eccentric_duration.value == pytest.approx(1.2, abs=0.15)
    if calibrated:
        check(result, legs)
        assert max(r.path_deviation.value for r in result.reps) < 0.01


def test_a_curved_bench_path_is_not_mistaken_for_racking():
    m = Motion(1.0)
    m.hold(1)
    legs = []
    for speed in (0.4, 0.3, 0.2):
        m.leg(-0.35, 1.2, shift=0.12)
        m.hold(0.5)
        legs.append(m.leg(0.35, 0.35 / speed, GRIND, shift=-0.12))
        m.hold(0.3)
    m.hold(0.5)
    result = analyse(m.film("bench"))
    check(result, legs)
    assert [r.path_deviation.value for r in result.reps] == pytest.approx([0.12] * 3, abs=0.01)


def test_walkout_and_rerack_alone_are_not_a_rep():
    m = Motion(1.4)
    m.hold(1)
    m.leg(0.07, 0.6)
    m.leg(-0.02, 1.0, shift=-0.4)
    m.hold(1)
    m.leg(0.02, 1.0, shift=0.4)
    m.leg(-0.07, 0.5)
    m.hold(1)
    assert analyse(m.film("squat")).reps == []


def test_missed_bench_that_spotters_guide_to_the_rack_is_not_called_made():
    m = Motion(1.0)
    m.hold(1)
    press(m, 0.35, [0.4, 0.3], pause_s=0.5)
    m.leg(-0.35, 1.2)
    m.leg(0.15, 1.0)
    m.leg(-0.05, 0.5)
    m.leg(0.25, 1.2, shift=-0.2)
    m.hold(1)
    assert [r.outcome.value for r in analyse(m.film("bench")).reps] == ["completed", "completed", "uncertain"]


def set_down(m: Motion) -> None:
    m.leg(-0.5, 0.8, DROP)
    m.hold(1.5)


def bounce(m: Motion) -> None:
    m.leg(-0.5, 0.7, DROP)


def drop(m: Motion) -> None:
    """Free fall from lockout; the plates rebound 20 cm, then 5 cm."""
    m.leg(-0.5, 0.32, ((0, 0), (1, 1)))
    for height, seconds in ((0.20, 0.2), (0.05, 0.1)):
        m.leg(height, seconds, ((0, 1), (1, 0)))
        m.leg(-height, seconds, ((0, 0), (1, 1)))
    m.hold(1.5)


@pytest.mark.parametrize("fps", [30, 60])
@pytest.mark.parametrize("land", [set_down, bounce, drop])
def test_deadlift_landings_never_add_a_rep(land, fps):
    m = Motion(0.225)
    m.hold(1)
    legs = pull(m, [0.5, 0.44, 0.38], land)
    m.hold(1)
    check(analyse(m.film("deadlift", fps)), legs)


def test_deadlift_missed_at_the_knee_after_two_good_ones():
    m = Motion(0.225)
    m.hold(1)
    legs = pull(m, [0.45, 0.38], set_down)
    legs.append(m.leg(0.22, 1.2))
    m.leg(-0.22, 0.4, DROP)
    m.hold(1)
    result = analyse(m.film("deadlift"))
    check(result, legs, ["completed", "completed", "failed"])
    assert result.reps[2].sticking_height.value == pytest.approx(44, abs=5)


def test_lone_pull_that_the_clip_cuts_off_is_not_completed_and_has_no_speed():
    m = Motion(0.225)
    m.hold(1)
    leg = m.leg(0.6, 1.5, GRIND)
    rep, = analyse(m.film("deadlift", stop=leg.start + 0.75 * 1.5)).reps
    assert rep.outcome.value == "uncertain"
    assert rep.mean_velocity.value is None and rep.mean_velocity.reason


def test_lone_pull_that_goes_down_without_a_hold_stays_uncertain():
    m = Motion(0.225)
    m.hold(1)
    m.leg(0.38, 1.5)                 # a tall lifter's miss just above the knee covers a short lifter's full range
    m.leg(-0.38, 0.5)
    m.hold(1)
    rep, = analyse(m.film("deadlift")).reps
    assert rep.outcome.value == "uncertain"


def test_summary_does_not_rule_out_a_miss_when_a_rep_was_cut_off():
    m = Motion(1.4)
    m.hold(1)
    legs = press(m, 0.6, [0.45, 0.4, 0.35])
    cut = analyse(m.film("squat", stop=(legs[2].start + legs[2].end) / 2))
    assert [r.outcome.value for r in cut.reps] == ["completed", "completed", "uncertain"]
    assert cut.failure.summary.startswith("No rep clearly failed.")
    assert analyse(m.film("squat")).failure.summary.startswith("No rep failed.")


@pytest.mark.parametrize("lift", ["squat", "deadlift"])
def test_clip_that_opens_mid_rep_says_so_and_withholds_velocity_loss(lift):
    m = Motion(1.4)
    m.hold(1)
    legs = press(m, 0.6, [0.5, 0.45, 0.4]) if lift == "squat" else pull(m, [0.5, 0.45, 0.4], set_down)
    m.hold(1)
    result = analyse(m.film(lift, begin=legs[0].start + 0.4))
    check(result, legs[1:])
    assert result.metrics.velocity_loss.value is None and "starts in the middle" in result.metrics.velocity_loss.reason
    assert "rep_hidden" in {i.code for i in result.issues}
    whole = analyse(m.film(lift))
    assert whole.metrics.velocity_loss.value == pytest.approx(20, abs=8) and whole.issues[0].code == "no_pose"


def squat_set() -> tuple[Motion, list[Leg]]:
    m = Motion(1.4)
    m.hold(0.8)
    legs = press(m, 0.6, [0.5, 0.4, 0.3])
    m.hold(0.4)
    return m, legs


@pytest.mark.parametrize("fps", [24, 25, 30, 60, 120, 240])
def test_frame_rates(fps):
    m, legs = squat_set()
    check(analyse(m.film("squat", fps)), legs)


def test_frame_rate_that_drops_in_the_middle_of_the_clip_keeps_peak_speed():
    m, legs = squat_set()
    clocks = [np.concatenate([np.arange(0, 5, 1 / a), np.arange(5, m.now, 1 / b)]) for a, b in ((60, 15), (15, 60))]
    for clock in clocks:
        reps = analyse(m.film("squat", times=clock)).reps
        assert [r.outcome.value for r in reps] == ["completed"] * 3
        for rep, leg in zip(reps, legs, strict=True):
            assert rep.peak_velocity.value == pytest.approx(leg.peak, rel=0.08)
            assert rep.rom.value == pytest.approx(leg.dy, abs=0.02)


def test_repeated_and_swapped_timestamps_change_nothing_that_matters():
    m, legs = squat_set()
    clock = np.repeat(np.arange(0, m.now, 1 / 30), 2)
    clock[[80, 82]] = clock[[82, 80]]
    check(analyse(m.film("squat", times=clock)), legs)


def test_landscape_video():
    m, legs = squat_set()
    check(analyse(m.film("squat", size=(1920, 1080), metres_per_pixel=0.004)), legs)


@pytest.mark.parametrize("turn", ["upside down", "on its side"])
def test_turned_video_is_refused_instead_of_measured_backwards(turn):
    tracked, _ = simulate_set("squat", 2)
    w, h = tracked.video.width, tracked.video.height
    for f in tracked.frames:
        for p in [f.bar, *f.pose]:
            p.x, p.y = (w - p.x, h - p.y) if turn == "upside down" else (p.y, w - p.x)
    issue = next(i for i in find_issues(tracked, []) if i.code == "off_axis")
    assert issue.severity == "blocking" and "Rotate" in issue.message
    assert analyse(tracked).failure.hypotheses[0].pattern == FailurePattern.inconclusive


def test_velocity_is_the_derivative_of_height():
    m, _ = squat_set()
    tr = build_trajectory(m.film("squat", 60, noise_px=0.3))
    error = np.gradient(tr.y_m, tr.t) - np.array(tr.v_mps)
    assert np.sqrt(np.mean(error[5:-5] ** 2)) < 0.02
