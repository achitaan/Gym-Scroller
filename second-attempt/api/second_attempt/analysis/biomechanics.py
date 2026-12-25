"""Per-rep and per-set measurements. Every number carries a 1-sigma that was propagated, not chosen."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import find_peaks

from second_attempt.analysis.segmentation import STILL_FRACTION, RepWindow
from second_attempt.analysis.trajectory import BarFit, fit_bar, long_gaps, scale_of
from second_attempt.contracts import (
    Basis,
    Lift,
    Measure,
    PhaseSpan,
    Rep,
    RepOutcome,
    SetMetrics,
    TrackedSet,
    Trajectory,
)

NO_SCALE = "This clip has no scale. Mark the plate edge so pixels can be turned into metres."
LOST_BAR = "The bar was hidden or the clip ended during this lift phase."
MIN_DIP_FRACTION = 0.05     # a velocity dip under 5 % of the peak is a wobble, not a sticking region
MIN_LANDMARK_SCORE = 0.5    # MediaPipe's own visibility threshold
ANGLE_SYSTEMATIC_DEG = 6.0  # assumed offset of 2D landmark angles from the true joint angle
DEPTH_SYSTEMATIC_M = 0.03   # assumed: hip and knee landmarks sit inside the joint, a few cm from the surface
EDGE_FRAMES = 0.7           # smallest 1-sigma of a phase edge, in frames
ONSET_FRACTION = 0.3        # the ramp from rest to 30 % of peak speed tells how sharp a phase edge is
EXTREME_FACTOR = 1.4        # picking the lowest or highest of many noisy samples is less certain than one sample
SIDES = {"left": (11, 13, 15, 23, 25, 27), "right": (12, 14, 16, 24, 26, 28)}


@dataclass
class Sticking:
    index: int
    peak_index: int


def sticking_point(v: np.ndarray, sigma: float) -> Sticking | None:
    """First local velocity minimum after the first peak of the concentric, if it stands clear of the noise."""
    needed = max(3 * sigma, MIN_DIP_FRACTION * float(v.max(initial=0.0)))
    dips, _ = find_peaks(-v, prominence=needed)
    for dip in dips:
        before = int(np.argmax(v[:dip])) if dip else 0
        if dip and v[before] - v[dip] >= needed:
            return Sticking(int(dip), before)
    return None


def measure_reps(tracked: TrackedSet, trajectory: Trajectory,
                 windows: list[RepWindow]) -> tuple[list[Rep], SetMetrics]:
    fit = fit_bar(tracked)
    coverage = tracking_coverage(tracked)
    if fit is None or not windows:
        reason = "No complete rep was found in this clip."
        return [], SetMetrics(reps_detected=0, velocity_loss=Measure.missing("%", reason),
                              best_mean_velocity=Measure.missing("m/s", reason),
                              rom_variability=Measure.missing("%", reason), tracking_coverage=coverage)
    scale = scale_of(tracked)
    lost = np.zeros(fit.t.size, bool)
    for a, b in long_gaps(fit.t, fit.seen):
        lost[a:b + 1] = True
    full = [fit.y[w.concentric[1]] - fit.y[w.concentric[0]] for w in windows if w.outcome == RepOutcome.completed]
    usual_rom = float(np.median(full)) if full else None
    pose = _pose_array(tracked)
    reps = [_measure_rep(i, w, tracked, fit, scale, lost, usual_rom, pose) for i, w in enumerate(windows, 1)]
    return reps, _set_metrics(windows, reps, fit, scale, lost, coverage)


def tracking_coverage(tracked: TrackedSet) -> float:
    return sum(f.bar.x is not None and f.bar.score > 0 for f in tracked.frames) / max(len(tracked.frames), 1)


def _span_confidence(fit: BarFit, a: int, b: int, relative_error: float) -> float:
    """Heuristic: how much of the phase was really seen, reduced as the error grows to half of the value."""
    return float(np.clip(fit.seen[a:b + 1].mean() * (1 - min(2 * relative_error, 0.9)), 0, 1))


def _edge_sigma(fit: BarFit, a: int, b: int) -> tuple[float, float]:
    """1-sigma in seconds of the start and the end of a phase.

    A bar that eases into motion has no sharp first moment: the velocity noise and the
    threshold for "still", divided by the acceleration there, say how far the detected edge can slip.
    """
    dt = float(fit.t[1] - fit.t[0])
    speed = np.abs(fit.v[a:b + 1])
    level = ONSET_FRACTION * max(float(speed.max()), 1e-9)
    ramp_up = max(int(np.argmax(speed >= level)), 1) * dt
    ramp_down = max(int(np.argmax(speed[::-1] >= level)), 1) * dt
    noise = float(np.hypot(np.median(fit.v_sigma[a:b + 1]), STILL_FRACTION * speed.max())) / level
    return float(np.hypot(EDGE_FRAMES * dt, ramp_up * noise)), float(np.hypot(EDGE_FRAMES * dt, ramp_down * noise))


def _rise(fit: BarFit, a: int, b: int) -> tuple[float, float, float]:
    """Travel in pixels, its sigma, and the sigma of the phase duration."""
    return (float(fit.y[b] - fit.y[a]), float(np.hypot(fit.y_sigma[a], fit.y_sigma[b])),
            float(np.hypot(*_edge_sigma(fit, a, b))))


def _mean_velocity(fit: BarFit, w: RepWindow) -> tuple[float, float]:
    """Pixels per second and its sigma without the scale error, which is shared by all reps of a clip."""
    a, b = w.concentric
    rise, rise_sigma, time_sigma = _rise(fit, a, b)
    duration = float(fit.t[b] - fit.t[a])
    mean = rise / duration
    return mean, float(np.hypot(rise_sigma / duration, mean * time_sigma / duration))


def _metric(value_px: float, sigma_px: float, unit: str, scale, confidence: float) -> Measure:
    if scale is None:
        return Measure.missing(unit, NO_SCALE)
    k, rel = scale
    return Measure(value=value_px * k, unit=unit, sigma=float(np.hypot(sigma_px * k, value_px * k * rel)),
                   confidence=confidence, basis=Basis.measured)


def _measure_rep(index: int, w: RepWindow, tracked: TrackedSet, fit: BarFit, scale, lost: np.ndarray,
                 usual_rom: float | None, pose) -> Rep:
    a, b = w.concentric
    broken = w.truncated or bool(lost[a:b + 1].any())
    t, v = fit.t, fit.v[a:b + 1]
    rise, rise_sigma, time_sigma = _rise(fit, a, b)
    stop = b if w.outcome == RepOutcome.failed else None
    noise = float(np.median(fit.v_sigma[a:b + 1]))
    found = None if broken or stop else sticking_point(v, noise)

    if broken:
        gone = {key: Measure.missing(unit, LOST_BAR) for key, unit in (
            ("mean_velocity", "m/s"), ("peak_velocity", "m/s"), ("rom", "m"), ("concentric_duration", "s"),
            ("path_deviation", "m"), ("sticking_velocity", "m/s"), ("sticking_height", "%"))}
        measures = gone
    else:
        mean, mean_sigma = _mean_velocity(fit, w)
        top = int(np.argmax(v))
        drift = fit.x[a:b + 1] - fit.x[a]
        far = int(np.argmax(np.abs(drift)))
        sticking_velocity, sticking_height = _sticking(fit, w, found, scale, usual_rom)
        measures = {
            "mean_velocity": _metric(mean, mean_sigma, "m/s", scale, _span_confidence(fit, a, b, mean_sigma / mean)),
            "peak_velocity": _metric(float(v[top]), EXTREME_FACTOR * float(fit.v_sigma[a + top]), "m/s", scale,
                                     _span_confidence(fit, a, b, fit.v_sigma[a + top] / max(v[top], 1e-9))),
            "rom": _metric(rise, rise_sigma, "m", scale, _span_confidence(fit, a, b, rise_sigma / rise)),
            "concentric_duration": _seconds(fit, a, b, time_sigma),
            "path_deviation": _metric(float(abs(drift[far])), float(np.hypot(fit.x_sigma[a], fit.x_sigma[a + far])),
                                      "m", scale, _span_confidence(fit, a, b, 0.1)),
            "sticking_velocity": sticking_velocity, "sticking_height": sticking_height,
        }

    ecc = w.eccentric
    if ecc is None:
        eccentric_duration = Measure.missing("s", "The lowering phase is not in the clip.")
    elif lost[ecc[0]:ecc[1] + 1].any():
        eccentric_duration = Measure.missing("s", LOST_BAR)
    else:
        eccentric_duration = _seconds(fit, *ecc, float(np.hypot(*_edge_sigma(fit, *ecc))))
    if tracked.lift == Lift.deadlift:
        pause = Measure.missing("s", "A deadlift starts from the floor, so there is no pause to time.")
    elif ecc is None:
        pause = Measure.missing("s", "The lowering phase is not in the clip.")
    else:
        pause = Measure(value=max(float(t[a] - t[ecc[1]]), 0.0), unit="s",
                        sigma=float(np.hypot(_edge_sigma(fit, *ecc)[1], _edge_sigma(fit, a, b)[0])),
                        confidence=_span_confidence(fit, ecc[1], a, 0.1), basis=Basis.measured)
    bottom_time = float(t[a]) if ecc is None else float(t[ecc[1]] + t[a]) / 2
    moment = a + found.index if found else stop
    return Rep(
        index=index, concentric=PhaseSpan(start_s=float(t[a]), end_s=float(t[b])),
        eccentric=PhaseSpan(start_s=float(t[ecc[0]]), end_s=float(t[ecc[1]])) if ecc else None,
        outcome=w.outcome, outcome_confidence=round(float(w.confidence), 3),
        eccentric_duration=eccentric_duration, pause_duration=pause,
        angles_at_sticking={} if moment is None or broken else _angles(pose, float(t[moment])),
        depth=_depth(tracked.lift, pose, bottom_time, scale), **measures)


def _seconds(fit: BarFit, a: int, b: int, sigma: float) -> Measure:
    seconds = float(fit.t[b] - fit.t[a])
    return Measure(value=seconds, unit="s", sigma=sigma, basis=Basis.measured,
                   confidence=_span_confidence(fit, a, b, sigma / max(seconds, 1e-9)))


def _sticking(fit: BarFit, w: RepWindow, found: Sticking | None, scale,
              usual_rom: float | None) -> tuple[Measure, Measure]:
    """Height is a share of the full concentric. A failed rep "sticks" where the bar stopped, measured against the
    lifter's completed reps or, without one, against how far the bar came down."""
    a, b = w.concentric
    if w.outcome == RepOutcome.failed:
        full = usual_rom
        if full is None and w.eccentric:
            full = float(fit.y[w.eccentric[0]] - fit.y[w.eccentric[1]])
        velocity = _metric(max(float(fit.v[b]), 0.0), float(fit.v_sigma[b]), "m/s", scale,
                           _span_confidence(fit, a, b, 0.1))
        if full is None:
            return velocity, Measure.missing("%", "There is no full rep in the clip to compare the height with.")
        rise, sigma, _ = _rise(fit, a, b)
        return velocity, Measure(value=float(np.clip(100 * rise / full, 0, 100)), unit="%",
                                 sigma=float(np.hypot(100 * sigma / full, 2.0)),
                                 confidence=_span_confidence(fit, a, b, 0.1), basis=Basis.measured)
    if found is None:
        reason = "The bar did not slow down and speed up again, so this rep has no sticking point."
        return Measure.missing("m/s", reason), Measure.missing("%", reason)
    i = a + found.index
    rise = fit.y[b] - fit.y[a]
    noise = float(fit.v_sigma[i])
    left = right = i                      # noise can move the minimum anywhere on its flat floor
    while left > a and fit.v[left - 1] <= fit.v[i] + EXTREME_FACTOR * noise:
        left -= 1
    while right < b and fit.v[right + 1] <= fit.v[i] + EXTREME_FACTOR * noise:
        right += 1
    spread = 100 * float(fit.y[right] - fit.y[left]) / rise / np.sqrt(12)
    step = 100 * float(fit.v[i]) * float(fit.t[1] - fit.t[0]) / rise
    sigma = float(np.sqrt(spread**2 + step**2 + (100 * fit.y_sigma[i] / rise) ** 2))
    confidence = _span_confidence(fit, a, b, noise / max(fit.v[a + found.peak_index] - fit.v[i], 1e-9))
    return (_metric(float(fit.v[i]), EXTREME_FACTOR * noise, "m/s", scale, confidence),
            Measure(value=float(100 * (fit.y[i] - fit.y[a]) / rise), unit="%", sigma=sigma, confidence=confidence,
                    basis=Basis.measured))


def _pose_array(tracked: TrackedSet) -> tuple[np.ndarray, np.ndarray] | None:
    """(times, frames x 33 x [x, y up, score]) for the frames with a complete pose."""
    frames = [f for f in tracked.frames if f.pose and len(f.pose) == 33]
    if not frames:
        return None
    return (np.array([f.t for f in frames]),
            np.array([[(p.x, -p.y, p.score) for p in f.pose] for f in frames], dtype=float))


def _around(pose, when: float) -> np.ndarray | None:
    """Landmarks within 0.1 s of ``when``; needs three frames so that the scatter can be estimated."""
    if pose is None:
        return None
    near = pose[1][np.abs(pose[0] - when) <= 0.1 + 1e-9]
    return near if near.shape[0] >= 3 else None


def _camera_side(near: np.ndarray) -> tuple[int, ...]:
    """The side the camera sees best."""
    return max(SIDES.values(), key=lambda ids: float(near[:, ids, 2].mean()))


def _angles(pose, when: float) -> dict[str, Measure]:
    """2D angles in the image plane of the side facing the camera. They equal joint angles only when side-on."""
    near = _around(pose, when)
    if near is None:
        return {}
    shoulder, elbow, wrist, hip, knee, ankle = _camera_side(near)
    out = {}
    for name, ids in (("knee", (hip, knee, ankle)), ("hip", (shoulder, hip, knee)),
                      ("elbow", (shoulder, elbow, wrist)), ("torso", (shoulder, hip))):
        if float(np.median(near[:, ids, 2], axis=0).min()) < MIN_LANDMARK_SCORE:
            out[name] = Measure.missing("deg", "The camera could not see these joints clearly at that moment.")
            continue
        points = near[:, ids, :2]
        if name == "torso":
            trunk = points[:, 0] - points[:, 1]
            values = np.degrees(np.arctan2(np.abs(trunk[:, 0]), trunk[:, 1]))
        else:
            u, w = points[:, 0] - points[:, 1], points[:, 2] - points[:, 1]
            cosine = (u * w).sum(1) / np.maximum(np.linalg.norm(u, axis=1) * np.linalg.norm(w, axis=1), 1e-9)
            values = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
        scatter = float(values.std(ddof=1) / np.sqrt(values.size))
        out[name] = Measure(value=float(np.median(values)), unit="deg",
                            sigma=float(np.hypot(scatter, ANGLE_SYSTEMATIC_DEG)),
                            confidence=0.6 * float(near[:, ids, 2].mean()), basis=Basis.estimated)
    return out


def _depth(lift: Lift, pose, when: float, scale) -> Measure:
    if lift != Lift.squat:
        return Measure.missing("m", "Depth is only measured for squats.")
    if scale is None:
        return Measure.missing("m", NO_SCALE)
    near = _around(pose, when)
    if near is None:
        return Measure.missing("m", "Your body was not visible at the bottom of the squat.")
    _, _, _, hip, knee, _ = _camera_side(near)
    if float(np.median(near[:, (hip, knee), 2], axis=0).min()) < MIN_LANDMARK_SCORE:
        return Measure.missing("m", "Your hip or knee was hidden at the bottom, often by the plates.")
    below = (near[:, knee, 1] - near[:, hip, 1]) * scale[0]
    return Measure(value=float(np.median(below)), unit="m",
                   sigma=float(np.hypot(below.std(ddof=1) / np.sqrt(below.size), DEPTH_SYSTEMATIC_M)),
                   confidence=0.6 * float(near[:, (hip, knee), 2].mean()), basis=Basis.estimated)


def _set_metrics(windows, reps, fit: BarFit, scale, lost, coverage: float) -> SetMetrics:
    whole = [w for w in windows if w.outcome == RepOutcome.completed
             and not lost[w.concentric[0]:w.concentric[1] + 1].any()]
    speeds = [_mean_velocity(fit, w) for w in whole]
    measured = [r.mean_velocity for r in reps
                if r.outcome == RepOutcome.completed and r.mean_velocity.value is not None]
    best = max(measured, key=lambda m: m.value, default=None)
    few = "This needs at least two completed reps that were fully in view."
    loss = variability = Measure.missing("%", few)
    if len(speeds) >= 2:
        (top, top_sigma), (last, last_sigma) = max(speeds), speeds[-1]
        error = 100 * last / top * float(np.hypot(top_sigma / top, last_sigma / last))
        loss = Measure(value=100 * (top - last) / top, unit="%", sigma=error, basis=Basis.measured,
                       confidence=float(np.clip(coverage * (1 - error / 50), 0, 1)))
        roms = np.array([_rise(fit, *w.concentric)[0] for w in whole])
        cv = 100 * float(roms.std(ddof=1) / roms.mean())
        variability = Measure(value=cv, unit="%", basis=Basis.measured, confidence=coverage * (1 - 1 / len(roms)),
                              sigma=float(np.hypot(cv / np.sqrt(2 * (len(roms) - 1)),
                                                   100 * np.median(fit.y_sigma[fit.seen]) / roms.mean())))
    if best is None:
        best = Measure.missing("m/s", NO_SCALE if scale is None else "No completed rep was fully in view.")
    return SetMetrics(reps_detected=len(reps), velocity_loss=loss, best_mean_velocity=best,
                      rom_variability=variability, tracking_coverage=coverage)
