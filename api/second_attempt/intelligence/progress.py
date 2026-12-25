"""Strength trend of one lifter on one lift. Never compares lifters."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

import numpy as np
from scipy import stats

from second_attempt.contracts import (
    Basis,
    E1RMPoint,
    ExerciseTemplate,
    Lift,
    LiftProgress,
    LoggedExercise,
    Measure,
    SetType,
    TrendVerdict,
    Workout,
)

from . import strength
from .lifts import exercise_lift, index_templates

MIN_SESSIONS = 4              # fewer cannot separate a line from session noise
MIN_SPAN_DAYS = 21            # strength does not change measurably faster than this
WINDOW_DAYS = 84              # "current" trend: one typical training block
STALE_DAYS = 42               # after six weeks without the lift the old trend no longer describes you
VERDICT_LEVEL = 0.975         # one-sided, so noise alone reads "improving" about 1 time in 40
MAX_FLAT_UNCERTAINTY = 0.01   # per week; a wider interval means "cannot tell", not "flat"
MIN_CHANGE = 0.0015           # per week; about 0.6% in a month, below what a lifter could act on
MIN_NOISE = 0.005             # relative; plate increments alone cause this much scatter
MAX_FIT_POINTS = 250
SYSTEMATIC_SHARE = 0.5        # part of the e1RM formula error that repeats every session and does not average out
SLOPE_PRIOR_PER_DAY = 0.0015  # about 1% per week
STALE_SIGMA_PER_WEEK = 0.01   # relative extra uncertainty per week since the last session
MAX_CORRELATION = 0.7         # between neighbouring sessions; more than this cannot be told from a trend
MIN_RATED = 4                 # top sets with an RPE before their median counts as your usual effort
MIN_SEGMENT = 5               # sessions on each side of a change point
Z80 = 1.2816
# Every pair of trend flexibility and relative session noise that the smoother may choose from.
_GRID = tuple(axis.ravel() for axis in np.meshgrid(
    (0.0, 1e-10, 1e-9, 1e-8, 1e-7), (0.005, 0.01, 0.015, 0.02, 0.03, 0.045, 0.07), indexing="ij"))


@dataclass(frozen=True)
class Trend:
    fitted: list[tuple[date, float, float, float]]
    current: Measure
    slope: Measure
    verdict: TrendVerdict
    reason: str
    change_points: list[date]
    change_words: list[str]


def _usual_rpe(exercises: Iterable[LoggedExercise]) -> float:
    """Median RPE of the heaviest sets that have one, or a stated assumption when too few are rated."""
    rated = []
    for exercise in exercises:
        top = _heaviest(exercise)
        rated += [s.rpe for s in exercise.sets if s.weight_kg == top and s.rpe is not None and s.type is SetType.normal]
    return float(np.median(rated)) if len(rated) >= MIN_RATED else strength.ASSUMED_RPE


def _heaviest(exercise: LoggedExercise) -> float:
    return max((s.weight_kg for s in exercise.sets if s.type is not SetType.warmup and s.weight_kg and s.reps),
               default=0.0)


def _best_points(workouts: Iterable[Workout], keep: Callable[[LoggedExercise], bool]) -> list[E1RMPoint]:
    kept = [(w, [e for e in w.exercises if keep(e)]) for w in workouts]
    # Reading one unrated session as an all-out effort puts a false dip of several percent into the trend.
    usual = _usual_rpe(e for _, exercises in kept for e in exercises)
    points = []
    for workout, exercises in kept:
        best: E1RMPoint | None = None
        for exercise in exercises:
            top = _heaviest(exercise)
            for logged in exercise.sets:
                estimate = strength.set_e1rm(logged, assumed_rpe=usual if logged.weight_kg == top else None)
                if estimate.value is None or (best and best.e1rm.value >= estimate.value):
                    continue
                best = E1RMPoint(day=workout.start_time.date(), workout_id=workout.id, e1rm=estimate,
                                 weight_kg=logged.weight_kg, reps=logged.reps, rpe=logged.rpe)
        if best:
            points.append(best)
    return sorted(points, key=lambda p: (p.day, p.workout_id))


def lift_points(workouts: list[Workout], templates: list[ExerciseTemplate], lift: Lift) -> list[E1RMPoint]:
    """Best estimated max per workout, oldest first."""
    by_id = index_templates(templates)
    return _best_points(workouts, lambda e: exercise_lift(e, by_id) is lift)


def exercise_points(workouts: list[Workout], template_id: str) -> list[E1RMPoint]:
    return _best_points(workouts, lambda e: e.template_id == template_id)


def correlation_factor(design: np.ndarray, residuals: np.ndarray, caution: float = 0.0) -> float:
    """How much to widen a standard error because neighbouring sessions share fatigue and form.

    Fitting a line leaves a negative lag-1 correlation even in independent sessions. The hat matrix term removes it.
    ``caution`` is added to the estimate, which a short log cannot pin down.
    """
    n, k = design.shape
    fitted_in = float(np.diag(design @ np.linalg.pinv(design), 1).sum()) / (n - k)
    lag = float(residuals[1:] @ residuals[:-1]) / max(float(residuals @ residuals), 1e-12) + fitted_in
    lag = min(MAX_CORRELATION, max(0.0, lag + caution))
    return math.sqrt((1 + lag) / (1 - lag))


def robust_line(t: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Huber line fit. Returns (coefficients, residuals, scale, slope standard error)."""
    x = np.column_stack([np.ones_like(t), t - t.mean()])
    w = np.ones_like(y)
    for _ in range(20):
        beta = np.linalg.solve((x.T * w) @ x, (x.T * w) @ y)
        residuals = y - x @ beta
        scale = 1.4826 * np.median(np.abs(residuals)) + 1e-12
        w = np.minimum(1.0, 1.345 * scale / np.maximum(np.abs(residuals), 1e-12))
        w = np.maximum(w, 0.05)
    dof = len(y) - 2
    s = max(math.sqrt(float((w * residuals**2).sum()) / dof), MIN_NOISE * abs(float(np.median(y))))
    se = s * math.sqrt(np.linalg.inv((x.T * w) @ x)[1, 1]) * correlation_factor(x, residuals)
    return np.array([beta[0] - beta[1] * t.mean(), beta[1]]), residuals, s, se


def _smooth(t: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Local linear trend smoother (integrated random walk plus noise). Mean and sd of the true level at t.

    A Kalman filter runs over a small grid of noise and flexibility at once; the likeliest pair is then smoothed.
    """
    centre = float(np.median(y))
    z, gaps = y / centre - 1, np.diff(t, prepend=t[0])
    weights = np.ones(len(t))
    for _ in range(2):
        likelihood, _ = _filter(z, gaps, weights, *_GRID)
        best = int(np.argmax(likelihood))
        q, noise = (float(axis[best]) for axis in _GRID)
        _, states = _filter(z, gaps, weights, q, noise)
        mean, variance = _backward(states)
        weights = np.minimum(1.0, (2.0 * noise / np.maximum(np.abs(z - mean), 1e-9)) ** 2)
    return centre * (1 + mean), centre * np.sqrt(np.maximum(variance, 0))


def _filter(z, gaps, weights, q, noise):
    """Log likelihood and, per session, the predicted and updated state (level, slope and their covariance)."""
    level, slope, p00, p01, p11 = 0.0, 0.0, 0.05, 0.0, SLOPE_PRIOR_PER_DAY**2
    likelihood, states = 0.0, []
    for value, gap, weight in zip(z.tolist(), gaps.tolist(), weights.tolist(), strict=True):
        level = level + gap * slope
        p00 = p00 + gap * (2 * p01 + gap * p11) + q * gap**3 / 3
        p01 = p01 + gap * p11 + q * gap**2 / 2
        p11 = p11 + q * gap
        predicted = (level, slope, p00, p01, p11)
        total = p00 + noise**2 / weight
        miss, k0, k1 = value - level, p00 / total, p01 / total
        likelihood = likelihood - 0.5 * (miss**2 / total + np.log(total))
        level, slope = level + k0 * miss, slope + k1 * miss
        p00, p01, p11 = p00 * (1 - k0), p01 * (1 - k0), p11 - k1 * p01
        states.append((gap, predicted, (level, slope, p00, p01, p11)))
    return likelihood, states


def _backward(states: list[tuple]) -> tuple[np.ndarray, np.ndarray]:
    """Rauch-Tung-Striebel pass: what later sessions say about earlier ones."""
    level, slope, s00, s01, s11 = states[-1][2]
    out = [(level, s00)]
    for (gap, ahead, _), (_, _, now) in zip(states[:0:-1], states[-2::-1], strict=True):
        a_level, a_slope, a00, a01, a11 = ahead
        n_level, n_slope, p00, p01, p11 = now
        det = a00 * a11 - a01**2
        f00, f01, f10, f11 = p00 + gap * p01, p01, p01 + gap * p11, p11
        g00, g01 = (f00 * a11 - f01 * a01) / det, (f01 * a00 - f00 * a01) / det
        g10, g11 = (f10 * a11 - f11 * a01) / det, (f11 * a00 - f10 * a01) / det
        d_level, d_slope = level - a_level, slope - a_slope
        d00, d01, d11 = s00 - a00, s01 - a01, s11 - a11
        level, slope = n_level + g00 * d_level + g01 * d_slope, n_slope + g10 * d_level + g11 * d_slope
        s00 = p00 + g00**2 * d00 + 2 * g00 * g01 * d01 + g01**2 * d11
        s01 = p01 + g00 * g10 * d00 + (g00 * g11 + g01 * g10) * d01 + g01 * g11 * d11
        s11 = p11 + g10**2 * d00 + 2 * g10 * g11 * d01 + g11**2 * d11
        out.append((level, s00))
    mean, variance = np.array(out[::-1]).T
    return mean, variance


def _change_points(t: np.ndarray, y: np.ndarray, limit: int = 3) -> list[int]:
    """Bends in a continuous piecewise line, added greedily while they beat a BIC-style penalty."""
    n, knots = len(t), []
    penalty = 3 * math.log(max(n, 2)) + 3  # 2 parameters per bend, plus a margin for having searched for it

    def cost(at: list[int]) -> float:
        x = np.column_stack([np.ones(n), t, *(np.maximum(0, t - t[k]) for k in at)])
        residuals = y - x @ np.linalg.lstsq(x, y, rcond=None)[0]
        return n * math.log(max(float(residuals @ residuals) / n, (MIN_NOISE * float(np.median(y))) ** 2))

    current = cost([]) if n >= 2 * MIN_SEGMENT else 0.0
    while len(knots) < limit:
        edges = [0, *sorted(knots), n - 1]
        options = [k for a, b in zip(edges, edges[1:], strict=False)
                   for k in range(a + MIN_SEGMENT, b - MIN_SEGMENT + 2)
                   if t[k] - t[a] >= 14 and t[b] - t[k] >= 14]
        if not options:
            break
        value, knot = min((cost([*knots, k]), k) for k in options)
        if current - value < penalty:
            break
        knots.append(knot)
        current = value
    return sorted(knots)


def _turns(t: np.ndarray, y: np.ndarray, knots: list[int]) -> list[str]:
    """Which way the trend turned at each bend. In words, because its date and size are too rough for figures."""
    x = np.column_stack([np.ones(len(t)), t, *(np.maximum(0, t - t[k]) for k in knots)])
    slopes = 7 * np.cumsum(np.linalg.lstsq(x, y, rcond=None)[0][1:]) / float(np.median(y))

    def name(slope: float) -> str:
        return "level" if abs(slope) < MIN_CHANGE else "rising" if slope > 0 else "falling"

    out = []
    for before, after in pairwise(slopes):
        was, now = name(before), name(after)
        steeper = "faster" if abs(after) > abs(before) else "more slowly"
        out.append(f"from {was} to {now}" if was != now else "slightly up" if was == "level" and after > before else
                   "slightly down" if was == "level" else f"{now} {steeper}")
    return out


def fit_trend(points: list[E1RMPoint], today: date) -> Trend:
    """Trend over best-per-session estimates, honest about when there is not enough to say."""
    points = [p for p in points if p.day <= today][-MAX_FIT_POINTS:]
    none_yet = TrendVerdict.not_enough_data
    if not points:
        reason = "No working sets of this lift are in your log yet."
        return Trend([], Measure.missing("kg", reason), Measure.missing("kg/week", reason), none_yet, reason, [], [])
    t = np.array([(p.day - points[0].day).days for p in points], float)
    y = np.array([p.e1rm.value for p in points])
    level, sd = _smooth(t, y)
    fitted = [(p.day, float(m), float(m - Z80 * s), float(m + Z80 * s))
              for p, m, s in zip(points, level, sd, strict=True)]
    idle = (today - points[-1].day).days
    # Without an RPE the unknown effort is the same guess every session, so none of that error averages out.
    formula_error = float(np.median([p.e1rm.sigma * (1 if p.rpe is None else SYSTEMATIC_SHARE) for p in points[-8:]]))
    stale = max(0.0, idle / 7 - 2) * STALE_SIGMA_PER_WEEK * level[-1]
    sigma = math.sqrt(sd[-1] ** 2 + formula_error**2 + stale**2)
    note = f" Your last session of this lift was {idle} days ago." if stale else ""
    current = Measure(value=float(level[-1]), unit="kg", sigma=sigma, basis=Basis.estimated,
                      confidence=strength.confidence_from(sigma / level[-1]),
                      reason=strength.METHOD + note)

    knots = _change_points(t, y)
    changes = [points[k].day for k in knots], _turns(t, y, knots)

    def undecided(reason: str, slope: Measure | None = None) -> Trend:
        return Trend(fitted, current, slope or Measure.missing("kg/week", reason), none_yet, reason, *changes)

    if idle > STALE_DAYS:
        return undecided(f"Your last session of this lift was {idle} days ago, too long to call a current trend.")
    recent = t >= t[-1] - WINDOW_DAYS
    if knots:
        after = t >= t[knots[-1]]
        if after.sum() >= MIN_SEGMENT and t[-1] - t[knots[-1]] >= MIN_SPAN_DAYS:
            recent &= after
    count, span = int(recent.sum()), int(np.ptp(t[recent]))
    if count < MIN_SESSIONS or span < MIN_SPAN_DAYS:
        return undecided(f"{count} usable session{'s' * (count != 1)} over {span} day{'s' * (span != 1)}. A trend "
                         f"needs at least {MIN_SESSIONS} sessions over {MIN_SPAN_DAYS} days.")
    line, _, _, se = robust_line(t[recent], y[recent])
    weekly, error = 7 * float(line[1]), 7 * se
    half = float(stats.t.ppf(VERDICT_LEVEL, count - 2)) * error
    slope = Measure(value=weekly, unit="kg/week", sigma=error, basis=Basis.estimated,
                    confidence=float(min(0.95, max(0.1, 1 - half / (0.03 * level[-1])))),
                    reason=f"Robust line through {count} sessions over {span} days.")
    percent, margin = 100 * weekly / level[-1], 100 * half / level[-1]
    # ± means one standard deviation everywhere. This wider range is the one the verdict uses, so it has a name.
    low, high = percent - margin, percent + margin
    detail = (f"{_signed(percent)}% per week ({2 * VERDICT_LEVEL - 1:.0%} range {_signed(low)} to {_signed(high)}) "
              f"over {count} sessions in {span} days.")
    if weekly > max(half, MIN_CHANGE * level[-1]):
        return Trend(fitted, current, slope, TrendVerdict.improving, f"Going up: {detail}", *changes)
    if weekly < -max(half, MIN_CHANGE * level[-1]):
        return Trend(fitted, current, slope, TrendVerdict.declining, f"Going down: {detail}", *changes)
    if margin > 100 * MAX_FLAT_UNCERTAINTY:
        return undecided(f"Your sessions vary too much to call it yet: {detail}", slope)
    return Trend(fitted, current, slope, TrendVerdict.flat, f"No clear change: {detail}", *changes)


def _signed(x: float) -> str:
    return f"{round(x, 1) + 0.0:+.1f}"          # the sum turns -0.0 into 0.0


def lift_progress(workouts: list[Workout], templates: list[ExerciseTemplate], lift: Lift, today: date) -> LiftProgress:
    by_id = index_templates(templates)
    seen = [w for w in workouts if w.start_time.date() <= today]
    points = lift_points(seen, templates, lift)
    trend = fit_trend(points, today)
    used: dict[str, None] = {}
    missed = 0
    for workout in seen:
        for exercise in workout.exercises:
            if exercise_lift(exercise, by_id) is lift:
                used[exercise.template_id] = None
                if workout.start_time.date() >= today - timedelta(days=WINDOW_DAYS):
                    missed += sum(map(strength.is_missed, exercise.sets))
    return LiftProgress(lift=lift, template_ids=list(used), points=points, fitted=trend.fitted,
                        current_e1rm=trend.current, slope_kg_per_week=trend.slope, verdict=trend.verdict,
                        verdict_reason=trend.reason, change_points=trend.change_points,
                        change_words=trend.change_words, missed_sets=missed)
