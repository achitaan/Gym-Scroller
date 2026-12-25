"""Compare the rep that broke, or came closest to it, with the lifter's own best rep.

DTW is ported from Gym-Scroller's ``_dtw_distance`` and extended with a band and the warping path. The invented
reference curves of that project are gone: the reference is always a rep this lifter performed.
"""
from __future__ import annotations

import numpy as np

from second_attempt.analysis.segmentation import height_and_velocity
from second_attempt.analysis.signal import resample_to
from second_attempt.analysis.trajectory import UNKNOWN_SIGMA_MPS
from second_attempt.contracts import Basis, Measure, Rep, RepComparison, RepOutcome, SetAnalysis, Trajectory

GRID = np.linspace(0, 100, 101)
DTW_BAND = 15               # Sakoe-Chiba half width in % of the rep; more would match lockout with the bottom
GAP_SIGMAS = 2.0            # a gap must exceed the 95 % noise band
GAP_PERSISTENCE = 8         # and stay there for 8 % of the range, so one bad frame cannot trigger it
TIE_FRACTION = 0.05         # mean speeds closer than this are within noise; the later rep is then the harder one
EDGE_PERCENT = 3            # speed against height is infinitely steep at the very bottom


def dtw(a: np.ndarray, b: np.ndarray, band: int) -> tuple[float, list[tuple[int, int]]]:
    """Distance per path step and the warping path as index pairs."""
    n, m = a.size, b.size
    band = max(band, abs(n - m))
    cost = np.full((n + 1, m + 1), np.inf)
    cost[0, 0] = 0.0
    for i in range(1, n + 1):
        for j in range(max(1, i - band), min(m, i + band) + 1):
            cost[i, j] = abs(a[i - 1] - b[j - 1]) + min(cost[i - 1, j - 1], cost[i - 1, j], cost[i, j - 1])
    path = [(n, m)]
    while path[-1] != (1, 1):
        i, j = path[-1]
        path.append(min(((i - 1, j - 1), (i - 1, j), (i, j - 1)), key=lambda step: cost[step]))
    return float(cost[n, m] / len(path)), [(i - 1, j - 1) for i, j in reversed(path)]


def rep_indices(trajectory: Trajectory, rep: Rep) -> tuple[int, int]:
    t = np.asarray(trajectory.t)
    return int(np.argmin(np.abs(t - rep.concentric.start_s))), int(np.argmin(np.abs(t - rep.concentric.end_s)))


def mean_speed(trajectory: Trajectory, rep: Rep) -> float:
    """Metres or pixels per second; only for ranking reps of one clip."""
    y, _ = height_and_velocity(trajectory)
    a, b = rep_indices(trajectory, rep)
    return float((y[b] - y[a]) / max(trajectory.t[b] - trajectory.t[a], 1e-9))


def subject_and_best(trajectory: Trajectory, reps: list[Rep]) -> tuple[Rep | None, Rep | None]:
    """The missed (or possibly missed) rep, else the slowest completed one, and the fastest other completed rep."""
    whole = [r for r in reps if r.concentric_duration.value is not None]
    done = [r for r in whole if r.outcome == RepOutcome.completed]
    missed = [r for r in whole if r.outcome == RepOutcome.failed] or [
        r for r in whole if r.outcome == RepOutcome.uncertain]
    subject = missed[-1] if missed else None
    if subject is None and done:
        slowest = min(mean_speed(trajectory, r) for r in done)
        subject = [r for r in done if mean_speed(trajectory, r) <= (1 + TIE_FRACTION) * slowest][-1]
    others = [r for r in done if r is not subject]
    return subject, max(others, key=lambda r: mean_speed(trajectory, r), default=None)


def compare(trajectory: Trajectory, reps: list[Rep], reference: SetAnalysis | None = None) -> RepComparison | None:
    subject, best = subject_and_best(trajectory, reps)
    if subject is None:
        return None
    source, label, other_clip = trajectory, "", False
    if best is not None:
        label = f"Your fastest rep of this set (rep {best.index})"
    elif reference is not None and reference.trajectory.y_m is not None and trajectory.y_m is not None:
        source, other_clip = reference.trajectory, True
        done = [r for r in reference.reps
                if r.outcome == RepOutcome.completed and r.mean_velocity.value is not None]
        best = max(done, key=lambda r: r.mean_velocity.value, default=None)
        if best is not None:
            load = f" at {reference.load_kg:g} kg" if reference.load_kg else ""
            label = f"Your fastest rep from {reference.created_at:%d %b %Y}{load} (rep {best.index})"
    if best is None:
        return None

    calibrated = trajectory.y_m is not None
    ref, sub = _curves(source, best), _curves(trajectory, subject)
    peak = max(float(ref["v"].max()), 1e-9)
    distance, path = dtw(ref["v"] / peak, sub["v"] / peak, DTW_BAND)
    failed = subject.outcome != RepOutcome.completed
    sigma = np.hypot(_noise(source, ref["sigma"], ref["v"], best, other_clip),
                     _noise(trajectory, sub["sigma"], sub["v"], subject, other_clip)) if calibrated else None
    diverges = _divergence(ref, sub, sigma, failed) if calibrated else Measure.missing(
        "%", "Without a scale the noise level in m/s is unknown, so a real gap cannot be told from wobble.")
    values = (lambda curve: [float(x) for x in curve]) if calibrated else (lambda curve: [None] * GRID.size)
    return RepComparison(
        reference_label=label, reference_rep=best.index, subject_rep=subject.index, dtw_distance=distance,
        dtw_path=path, grid=GRID.tolist(), reference_velocity=values(ref["v"]), subject_velocity=values(sub["v"]),
        velocity_sigma=[None] * GRID.size if sigma is None else [
            None if s >= UNKNOWN_SIGMA_MPS / 2 else float(s) for s in sigma],
        diverges_at=diverges, summary=_summary(ref, sub, subject, diverges, failed))


def _curves(trajectory: Trajectory, rep: Rep) -> dict[str, np.ndarray]:
    """Concentric velocity on the 0..100 % time grid, plus the climb needed to look at it by height."""
    a, b = rep_indices(trajectory, rep)
    y, v = height_and_velocity(trajectory)
    t = np.asarray(trajectory.t[a:b + 1])
    percent = 100 * (t - t[0]) / (t[-1] - t[0])
    sigma = np.asarray(trajectory.v_sigma_mps[a:b + 1]) if trajectory.v_sigma_mps is not None else np.zeros(t.size)
    return {"v": resample_to(percent, v[a:b + 1], GRID), "sigma": resample_to(percent, sigma, GRID),
            "climb": np.maximum.accumulate(resample_to(percent, y[a:b + 1] - y[a], GRID))}


def _noise(trajectory: Trajectory, sigma: np.ndarray, v: np.ndarray, rep: Rep, keep_scale: bool) -> np.ndarray:
    """Within one clip the scale error multiplies both reps alike and cannot create a gap, so it is taken out."""
    if keep_scale:
        return sigma
    a, b = rep_indices(trajectory, rep)
    speed = np.abs(np.asarray(trajectory.v_mps[a:b + 1]))
    total = np.asarray(trajectory.v_sigma_mps[a:b + 1])
    fastest = int(np.argmax(speed))
    slowest = float(total.min())
    rel = np.sqrt(max(total[fastest] ** 2 - slowest**2, 0.0)) / max(float(speed[fastest]), 1e-9)
    return np.maximum(np.sqrt(np.maximum(sigma**2 - (rel * v) ** 2, 0.0)), slowest)


def _divergence(ref, sub, sigma: np.ndarray, failed: bool) -> Measure:
    full = float(ref["climb"][-1])
    ref_height = 100 * ref["climb"] / full
    sub_height = 100 * sub["climb"] / (full if failed else float(sub["climb"][-1]))
    reach = min(100.0, float(sub_height[-1]))
    heights = np.arange(EDGE_PERCENT, reach - (0 if failed else EDGE_PERCENT) + 1e-9)
    if heights.size < GAP_PERSISTENCE:
        return Measure.missing("%", "The bar moved too little to compare the two reps.")
    gap = np.interp(heights, ref_height, ref["v"]) - np.interp(heights, sub_height, sub["v"])
    noise = np.interp(heights, sub_height, sigma)
    over = gap > GAP_SIGMAS * noise
    steady = np.flatnonzero(np.convolve(over, np.ones(GAP_PERSISTENCE), mode="valid") >= GAP_PERSISTENCE - 0.5)
    if steady.size == 0:
        return Measure.missing("%", "The two reps never differ by more than the measurement noise.")
    first = int(steady[0])
    slope = max(float(np.gradient(gap)[first]), 1e-3)
    return Measure(value=float(heights[first]), unit="%", basis=Basis.measured,
                   sigma=float(np.clip(noise[first] / slope, 2.0, 25.0)),
                   confidence=float(np.clip(np.median(gap[first:] / noise[first:]) / 6, 0.2, 0.95)))


def divergence_words(percent: float) -> str:
    return "right from the start" if percent <= EDGE_PERCENT + 2 else f"from about {percent:.0f}% of the way up"


def _summary(ref, sub, subject: Rep, diverges: Measure, failed: bool) -> str:
    name = f"Rep {subject.index}"
    if diverges.value is None:
        return f"{name} could not be separated from the reference rep. {diverges.reason}"
    where = divergence_words(diverges.value)
    if failed:
        full = float(ref["climb"][-1])
        return (f"{name} is slower than the reference {where} and stops at about "
                f"{100 * float(sub['climb'][-1]) / full:.0f}%.")
    slower = 100 * (1 - float(sub["v"].mean()) / float(ref["v"].mean()))
    return f"{name} is slower than the reference {where}, {slower:.0f}% slower on average."


def sticking_features(v: np.ndarray, sticking_index: int) -> tuple[float, float]:
    """Ported curve features: speed regained after the sticking point and late velocity, both relative to peak."""
    peak = max(float(v.max()), 1e-9)
    regained = float(v[sticking_index:].max() - v[sticking_index]) / peak
    late = float(np.mean(v[int(0.8 * v.size):])) / peak
    return regained, late
