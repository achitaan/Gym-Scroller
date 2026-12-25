"""Strength trend of one lifter on one lift. Never compares lifters."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta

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
MAX_FLAT_UNCERTAINTY = 0.015  # per week; a wider interval means "cannot tell", not "flat"
MIN_CHANGE = 0.0015           # per week; about 0.6% in a month, below what a lifter could act on
MIN_NOISE = 0.005             # relative; plate increments alone cause this much scatter
MAX_FIT_POINTS = 250
SYSTEMATIC_SHARE = 0.5        # part of the e1RM formula error that repeats every session and does not average out
SLOPE_PRIOR_PER_DAY = 0.0015  # about 1% per week
STALE_SIGMA_PER_WEEK = 0.01   # relative extra uncertainty per week since the last session
MIN_SEGMENT = 5               # sessions on each side of a change point
Z80 = 1.2816


@dataclass(frozen=True)
class Trend:
    fitted: list[tuple[date, float, float, float]]
    current: Measure
    slope: Measure
    verdict: TrendVerdict
    reason: str
    change_points: list[date]


def _best_points(workouts: Iterable[Workout], keep: Callable[[LoggedExercise], bool]) -> list[E1RMPoint]:
    points = []
    for workout in workouts:
        best: E1RMPoint | None = None
        for exercise in filter(keep, workout.exercises):
            for logged in exercise.sets:
                estimate = strength.set_e1rm(logged)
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
    # Neighbouring sessions share fatigue. Widen the error by the lag-1 correlation when it is positive.
    rho = float(np.clip((residuals[1:] @ residuals[:-1]) / max(residuals @ residuals, 1e-12), 0, 0.5))
    se = s * math.sqrt(np.linalg.inv((x.T * w) @ x)[1, 1] * (1 + rho) / (1 - rho))
    return np.array([beta[0] - beta[1] * t.mean(), beta[1]]), residuals, s, se


def _smooth(t: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Local linear trend smoother (integrated random walk plus noise). Mean and sd of the true level at t.

    Batch form of the Kalman smoother; noise and flexibility are picked by marginal likelihood on a small grid.
    """
    n, centre = len(t), float(np.median(y))
    z, s = y / centre - 1, t - t[0]
    low, high = np.minimum.outer(s, s), np.maximum.outer(s, s)
    walk = low**2 * high / 2 - low**3 / 6
    prior = 0.05 + SLOPE_PRIOR_PER_DAY**2 * np.outer(s, s)
    weights = np.ones(n)
    for _ in range(2):
        best = None
        for q in (0.0, 1e-10, 1e-9, 1e-8, 1e-7):
            signal = prior + q * walk
            for noise in (0.005, 0.01, 0.015, 0.02, 0.03, 0.045, 0.07):
                chol = np.linalg.cholesky(signal + np.diag(noise**2 / weights))
                half = np.linalg.solve(chol, z)
                likelihood = -0.5 * half @ half - np.log(np.diag(chol)).sum()
                if best is None or likelihood > best[0]:
                    best = (likelihood, signal, chol, half, noise)
        _, signal, chol, half, noise = best
        gain = np.linalg.solve(chol, signal)
        mean = gain.T @ half
        weights = np.minimum(1.0, (2.0 * noise / np.maximum(np.abs(z - mean), 1e-9)) ** 2)
    variance = np.maximum(np.diag(signal) - (gain**2).sum(axis=0), 0)
    return centre * (1 + mean), centre * np.sqrt(variance)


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


def fit_trend(points: list[E1RMPoint], today: date) -> Trend:
    """Trend over best-per-session estimates, honest about when there is not enough to say."""
    points = [p for p in points if p.day <= today][-MAX_FIT_POINTS:]
    none_yet = TrendVerdict.not_enough_data
    if not points:
        reason = "No working sets of this lift are in your log yet."
        return Trend([], Measure.missing("kg", reason), Measure.missing("kg/week", reason), none_yet, reason, [])
    t = np.array([(p.day - points[0].day).days for p in points], float)
    y = np.array([p.e1rm.value for p in points])
    level, sd = _smooth(t, y)
    fitted = [(p.day, float(m), float(m - Z80 * s), float(m + Z80 * s))
              for p, m, s in zip(points, level, sd, strict=True)]
    idle = (today - points[-1].day).days
    formula_error = SYSTEMATIC_SHARE * float(np.median([p.e1rm.sigma for p in points[-8:]]))
    stale = max(0.0, idle / 7 - 2) * STALE_SIGMA_PER_WEEK * level[-1]
    sigma = math.sqrt(sd[-1] ** 2 + formula_error**2 + stale**2)
    note = f" Your last session of this lift was {idle} days ago." if stale else ""
    current = Measure(value=float(level[-1]), unit="kg", sigma=sigma, basis=Basis.estimated,
                      confidence=strength.confidence_from(sigma / level[-1]),
                      reason=strength.METHOD + note)

    knots = _change_points(t, y)
    changes = [points[k].day for k in knots]

    def undecided(reason: str, slope: Measure | None = None) -> Trend:
        return Trend(fitted, current, slope or Measure.missing("kg/week", reason), none_yet, reason, changes)

    if idle > STALE_DAYS:
        return undecided(f"Your last session of this lift was {idle} days ago, too long to call a current trend.")
    recent = t >= t[-1] - WINDOW_DAYS
    if knots:
        after = t >= t[knots[-1]]
        if after.sum() >= MIN_SEGMENT and t[-1] - t[knots[-1]] >= MIN_SPAN_DAYS:
            recent &= after
    count, span = int(recent.sum()), int(np.ptp(t[recent]))
    if count < MIN_SESSIONS or span < MIN_SPAN_DAYS:
        return undecided(f"{count} usable session{'s' * (count != 1)} over {span} days. A trend needs at least "
                         f"{MIN_SESSIONS} sessions over {MIN_SPAN_DAYS} days.")
    line, _, _, se = robust_line(t[recent], y[recent])
    weekly, error = 7 * float(line[1]), 7 * se
    half = float(stats.t.ppf(VERDICT_LEVEL, count - 2)) * error
    slope = Measure(value=weekly, unit="kg/week", sigma=error, basis=Basis.estimated,
                    confidence=float(min(0.95, max(0.1, 1 - half / (MAX_FLAT_UNCERTAINTY * 2 * level[-1])))),
                    reason=f"Robust line through {count} sessions over {span} days.")
    percent, margin = 100 * weekly / level[-1], 100 * half / level[-1]
    detail = f"{percent:+.1f}% per week (plus or minus {margin:.1f}) over {count} sessions in {span} days."
    if weekly > max(half, MIN_CHANGE * level[-1]):
        return Trend(fitted, current, slope, TrendVerdict.improving, f"Going up: {detail}", changes)
    if weekly < -max(half, MIN_CHANGE * level[-1]):
        return Trend(fitted, current, slope, TrendVerdict.declining, f"Going down: {detail}", changes)
    if margin > 100 * MAX_FLAT_UNCERTAINTY:
        return undecided(f"Your sessions vary too much to call it yet: {detail}", slope)
    return Trend(fitted, current, slope, TrendVerdict.flat, f"No clear change: {detail}", changes)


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
                        verdict_reason=trend.reason, change_points=trend.change_points, missed_sets=missed)
