import re
import time
from datetime import timedelta

import numpy as np
import pytest

from second_attempt.contracts import Lift, LoggedSet, SetType, TrendVerdict
from second_attempt.intelligence.history import similar_sets
from second_attempt.intelligence.progress import lift_progress

from .builders import START, TEMPLATES, simulate, single, twice_weekly, workout


def progress_of(workouts, today=None):
    return lift_progress(workouts, TEMPLATES, Lift.squat, today or max(w.start_time.date() for w in workouts))


def test_empty_history():
    p = lift_progress([], [], Lift.squat, START)
    assert p.verdict is TrendVerdict.not_enough_data and p.points == [] and p.current_e1rm.value is None
    assert p.current_e1rm.reason and p.slope_kg_per_week.reason


def test_known_slope_and_level_are_covered_by_their_uncertainty():
    slope_hits = level_hits = 0
    seeds = 100
    for seed in range(seeds):
        days = twice_weekly(10)
        p = progress_of(simulate(lambda d: 180 + d / 7, days, seed=seed))
        slope_hits += abs(p.slope_kg_per_week.value - 1.0) <= 2 * p.slope_kg_per_week.sigma
        level_hits += abs(p.current_e1rm.value - (180 + days[-1] / 7)) <= 2 * p.current_e1rm.sigma
    assert slope_hits >= 85 and level_hits >= 90


def test_band_covers_true_strength():
    inside = total = 0
    for seed in range(40):
        days = twice_weekly(10)
        p = progress_of(simulate(lambda d: 180 + d / 7, days, seed=seed))
        for (_, _, low, high), d in zip(p.fitted, days, strict=True):
            inside += low <= 180 + d / 7 <= high
            total += 1
    assert 0.65 <= inside / total <= 0.95


def test_clear_progress_and_decline_are_called():
    assert progress_of(simulate(lambda d: 180 + 1.5 * d / 7, twice_weekly(12))).verdict is TrendVerdict.improving
    assert progress_of(simulate(lambda d: 200 - 1.5 * d / 7, twice_weekly(12))).verdict is TrendVerdict.declining


def test_noise_alone_is_rarely_called_progress():
    verdicts = [progress_of(simulate(lambda d: 180, twice_weekly(10), seed=s)).verdict for s in range(200)]
    assert verdicts.count(TrendVerdict.improving) <= 14  # 2.5% by design, 7% allowed
    assert verdicts.count(TrendVerdict.flat) >= 150


def test_stall_after_progress_is_found():
    def strength(d):
        return 160 + 3 * min(d, 70) / 7

    found = 0
    for seed in range(30):
        p = progress_of(simulate(strength, twice_weekly(20), noise=0.012, seed=seed))
        found += p.verdict is TrendVerdict.flat and any(
            abs((c - START).days - 70) <= 21 for c in p.change_points)
    assert found >= 24


def test_too_few_or_too_short_is_not_enough_data():
    assert progress_of(simulate(lambda d: 180, [0, 10, 25])).verdict is TrendVerdict.not_enough_data
    assert progress_of(simulate(lambda d: 180 + d, [0, 3, 6, 9, 12])).verdict is TrendVerdict.not_enough_data


def test_old_data_is_not_a_current_trend():
    log = simulate(lambda d: 180 + d / 7, twice_weekly(10))
    fresh, stale = progress_of(log), progress_of(log, START + timedelta(days=200))
    assert stale.verdict is TrendVerdict.not_enough_data
    assert stale.current_e1rm.sigma > fresh.current_e1rm.sigma


def test_one_typo_does_not_move_the_estimate_much():
    log = simulate(lambda d: 180, twice_weekly(10), noise=0.01)
    log[8] = workout(log[8].start_time.date(), [single(300)])
    assert progress_of(log).current_e1rm.value == pytest.approx(180, rel=0.03)


def test_missed_sets_and_future_workouts():
    miss = [single(180), LoggedSet(index=1, weight_kg=190, reps=0),
            LoggedSet(index=2, type=SetType.failure, weight_kg=150, reps=4)]
    p = progress_of([workout(START, miss), workout(START + timedelta(days=5), miss)], START)
    assert p.missed_sets == 2 and len(p.points) == 1


def test_other_lifts_do_not_leak_in():
    from .builders import PAUSE_SQUAT
    log = [workout(START, [single(100)], PAUSE_SQUAT)]
    assert progress_of(log).points == []


def test_similar_sets_ranks_the_closest_and_skips_warmups():
    sets = {0: (100, 5), 7: (102.5, 5), 14: (150, 5), 21: (100, 1)}
    log = [workout(START + timedelta(days=d), [LoggedSet(index=0, type=SetType.warmup, weight_kg=100, reps=5),
                                               LoggedSet(index=1, weight_kg=w, reps=r)]) for d, (w, r) in sets.items()]
    found = similar_sets(log, TEMPLATES, Lift.squat, 100, 5)
    assert [f.day for f in found[:2]] == [START, START + timedelta(days=7)]
    assert found[0].similarity == pytest.approx(1) and found[0].set.index == 1
    assert START + timedelta(days=14) not in [f.day for f in found]
    assert similar_sets([], [], Lift.squat, 100, 5) == [] == similar_sets(log, TEMPLATES, Lift.bench, 100, 5)
    assert similar_sets(log, TEMPLATES, Lift.squat, None, 5) == []
    assert np.all(np.diff([f.similarity for f in found]) <= 1e-3)


def test_a_session_without_rpe_is_not_a_false_dip():
    """Constant strength: 5 reps at RPE 8 every time, but every third RPE was never typed in."""
    log = [workout(START + timedelta(days=d),
                   [LoggedSet(index=0, weight_kg=150, reps=5, rpe=None if i % 3 == 2 else 8)])
           for i, d in enumerate(twice_weekly(8))]
    points = progress_of(log).points
    assert max(p.e1rm.value for p in points) == pytest.approx(min(p.e1rm.value for p in points))
    rated, unrated = points[0], points[2]
    assert unrated.rpe is None and unrated.e1rm.sigma > rated.e1rm.sigma and "RPE 8 was assumed" in unrated.e1rm.reason


def test_one_day_is_singular():
    assert "over 1 day." in progress_of(simulate(lambda d: 180, [0, 1])).verdict_reason


def test_the_trend_names_its_range_and_agrees_with_the_slope():
    p = progress_of(simulate(lambda d: 180 + d / 7, twice_weekly(10), seed=2))
    centre, low, high = (float(x) for x in re.search(
        r"([+-][\d.]+)% per week \(95% range ([+-][\d.]+) to ([+-][\d.]+)\)", p.verdict_reason).groups())
    per_kg = 100 / p.current_e1rm.value
    assert centre == pytest.approx(p.slope_kg_per_week.value * per_kg, abs=0.06)
    sigma = p.slope_kg_per_week.sigma * per_kg
    assert 1.9 * sigma < (high - low) / 2 + 0.1 and (high - low) / 2 - 0.1 < 2.3 * sigma
    assert "plus or minus" not in p.verdict_reason and "-0.0" not in p.verdict_reason


@pytest.mark.parametrize(("strength", "words"), [
    (lambda d: 160 + 3 * min(d, 70) / 7, "from rising to level"),
    (lambda d: 180 + 3 * max(0, d - 70) / 7, "from level to rising"),
    (lambda d: 180 - 3 * max(0, d - 70) / 7, "from level to falling"),
    (lambda d: 180 + 4 * min(d, 70) / 7 - 3 * max(0, d - 70) / 7, "from rising to falling")])
def test_a_change_point_says_which_way_the_trend_turned(strength, words):
    p = progress_of(simulate(strength, twice_weekly(20), noise=0.004, seed=3))
    assert len(p.change_words) == len(p.change_points) >= 1
    nearest = min(range(len(p.change_points)), key=lambda i: abs((p.change_points[i] - START).days - 70))
    assert p.change_words[nearest] == words


def test_years_of_training_are_read_quickly():
    log = simulate(lambda d: 150 + d / 100, list(range(0, 3000, 2)))
    began = time.process_time()
    p = progress_of(log)
    assert len(p.points) == 1500 and time.process_time() - began < 1
    assert p.current_e1rm.value == pytest.approx(180, rel=0.03)
