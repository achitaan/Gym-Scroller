"""Per-rep and per-set measurements. Every number carries a 1-sigma that was propagated, not chosen."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import find_peaks

from second_attempt.analysis.pose import PoseTrack, pose_track, value_at
from second_attempt.analysis.segmentation import STILL_FRACTION, RepWindow, phase, starts_mid_rep
from second_attempt.analysis.trajectory import BarFit, fit_bar, hidden_movement, long_gaps, scale_of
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
MIN_POSED_FRAMES = 3        # a line plus one frame to judge the scatter by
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
    pose = pose_track(tracked)
    reps = [_measure_rep(i, w, tracked, fit, scale, lost, usual_rom, pose) for i, w in enumerate(windows, 1)]
    metrics = _set_metrics(windows, reps, fit, scale, lost, coverage, hidden_movement(tracked, fit))
    if metrics.velocity_loss.value is not None and starts_mid_rep(fit.t, fit.y, tracked.lift):
        metrics.velocity_loss = Measure.missing(
            "%", "The clip starts in the middle of a rep, so your fastest rep may be missing from the comparison.")
    return reps, metrics


def tracking_coverage(tracked: TrackedSet) -> float:
    return sum(f.bar.x is not None and f.bar.score > 0 for f in tracked.frames) / max(len(tracked.frames), 1)


def _span_confidence(fit: BarFit, a: int, b: int, relative_error: float) -> float:
    """Heuristic: how much of the phase was really seen, reduced as the error grows to half of the value."""
    return float(np.clip(fit.seen[a:b + 1].mean() * (1 - min(2 * relative_error, 0.9)), 0, 1))


@dataclass
class Spread:
    """1-sigma of the numbers that depend on where a phase starts and ends. Pixels and seconds."""
    rise: float
    duration: float
    mean: float
    start: float
    end: float


def _spread(fit: BarFit, a: int, b: int, reach: tuple[int, int]) -> Spread:
    """Repeat the edge search with the clip's own noise added and see how much the answers move.

    Noise does not only blur the heights at the edges, it moves the edges themselves, and by an amount that depends
    on how gently the bar starts and stops. On top of that comes what noise cannot show: the frame spacing, and
    that "still" is a threshold, so the slow foot of a ramp is cut off.
    """
    sign = 1.0 if fit.y[b] >= fit.y[a] else -1.0
    low, high = min(reach[0], a), max(reach[1], b)
    y = sign * (fit.y[low:high + 1, None] + fit.y_draws[low:high + 1])
    v = sign * (fit.v[low:high + 1, None] + fit.v_draws[low:high + 1])
    middle = a - low + int(np.argmax(sign * (fit.y[a:b + 1] - fit.y[a]) >= 0.5 * abs(fit.y[b] - fit.y[a])))
    middle = min(max(middle, 1), high - low - 1)
    bottoms, tops = y[:middle].argmin(0), middle + y[middle:].argmax(0)
    edges = np.array([phase(y[:, d], v[:, d], bottoms[d], tops[d]) for d in range(y.shape[1])])
    t = fit.t[low:high + 1]
    draws = np.arange(y.shape[1])
    rise = y[edges[:, 1], draws] - y[edges[:, 0], draws]
    duration = t[edges[:, 1]] - t[edges[:, 0]]

    dt = float(fit.t[1] - fit.t[0])
    speed = np.abs(fit.v[a:b + 1])
    fast = speed >= ONSET_FRACTION * float(speed.max())
    foot = STILL_FRACTION / ONSET_FRACTION * dt
    blur = [float(np.hypot(EDGE_FRAMES * dt, foot * max(int(np.argmax(side)), 1))) for side in (fast, fast[::-1])]

    def rms(values, estimate) -> float:
        return float(np.sqrt(np.mean((values - estimate) ** 2)))

    whole, seconds = float(abs(fit.y[b] - fit.y[a])), float(fit.t[b] - fit.t[a])
    mean = whole / seconds
    return Spread(rise=rms(rise, whole), duration=float(np.hypot(rms(duration, seconds), np.hypot(*blur))),
                  mean=float(np.hypot(rms(rise / duration, mean), mean * np.hypot(*blur) / seconds)),
                  start=float(np.hypot(rms(t[edges[:, 0]], fit.t[a]), blur[0])),
                  end=float(np.hypot(rms(t[edges[:, 1]], fit.t[b]), blur[1])))


def _rise(fit: BarFit, w: RepWindow) -> float:
    return float(fit.y[w.concentric[1]] - fit.y[w.concentric[0]])


def _mean_velocity(fit: BarFit, w: RepWindow) -> float:
    return _rise(fit, w) / float(fit.t[w.concentric[1]] - fit.t[w.concentric[0]])


def _lowering_spread(fit: BarFit, w: RepWindow) -> Spread:
    """The lowering borders on the rise at one end; at the other the bar may have rested, so look 1 s further."""
    (a, b), (rise_a, rise_b) = w.eccentric, w.concentric
    second, middle = round(1 / float(fit.t[1] - fit.t[0])), (rise_a + rise_b) // 2
    reach = (max(a - second, 0), middle) if a < rise_a else (middle, min(b + second, fit.t.size - 1))
    return _spread(fit, a, b, reach)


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
    rise, spread = _rise(fit, w), _spread(fit, a, b, w.reach)
    stop = b if w.outcome == RepOutcome.failed else None
    noise = float(np.median(fit.v_sigma[a:b + 1]))
    found = None if broken or stop else sticking_point(v, noise)

    if broken:
        gone = {key: Measure.missing(unit, LOST_BAR) for key, unit in (
            ("mean_velocity", "m/s"), ("peak_velocity", "m/s"), ("rom", "m"), ("concentric_duration", "s"),
            ("path_deviation", "m"), ("sticking_velocity", "m/s"), ("sticking_height", "%"))}
        measures = gone
    else:
        mean = _mean_velocity(fit, w)
        top = int(np.argmax(v))
        drift = fit.x[a:b + 1] - fit.x[a]
        far = int(np.argmax(np.abs(drift)))
        sticking_velocity, sticking_height = _sticking(fit, w, found, scale, usual_rom, spread)
        measures = {
            "mean_velocity": _metric(mean, spread.mean, "m/s", scale, _span_confidence(fit, a, b, spread.mean / mean)),
            "peak_velocity": _metric(float(v[top]), EXTREME_FACTOR * float(fit.v_sigma[a + top]), "m/s", scale,
                                     _span_confidence(fit, a, b, fit.v_sigma[a + top] / max(v[top], 1e-9))),
            "rom": _metric(rise, spread.rise, "m", scale, _span_confidence(fit, a, b, spread.rise / rise)),
            "concentric_duration": _seconds(fit, a, b, spread.duration),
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
        eccentric_duration = _seconds(fit, *ecc, _lowering_spread(fit, w).duration)
    if tracked.lift == Lift.deadlift:
        pause = Measure.missing("s", "A deadlift starts from the floor, so there is no pause to time.")
    elif ecc is None:
        pause = Measure.missing("s", "The lowering phase is not in the clip.")
    else:
        pause = Measure(value=max(float(t[a] - t[ecc[1]]), 0.0), unit="s",
                        sigma=float(np.hypot(_lowering_spread(fit, w).end, spread.start)),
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
              usual_rom: float | None, spread: Spread) -> tuple[Measure, Measure]:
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
        return velocity, Measure(value=float(np.clip(100 * _rise(fit, w) / full, 0, 100)), unit="%",
                                 sigma=float(np.hypot(100 * spread.rise / full, 2.0)),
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


def _camera_side(image: np.ndarray) -> tuple[int, ...]:
    """The side the camera sees best."""
    return max(SIDES.values(), key=lambda ids: float(image[:, ids, 2].mean()))


def _posed(pose: PoseTrack | None, when: float) -> np.ndarray:
    """Posed frames around ``when``; empty when the body was not tracked there or too rarely to fit."""
    if pose is None or not pose.covers(when):
        return np.zeros(0, dtype=int)
    near = pose.near(when)
    return near if near.size >= MIN_POSED_FRAMES else np.zeros(0, dtype=int)


def _angles(pose: PoseTrack | None, when: float) -> dict[str, Measure]:
    """2D angles in the image plane of the side facing the camera. They equal joint angles only when side-on."""
    near = _posed(pose, when)
    if near.size == 0:
        reason = "Your body was not tracked at the moment the bar was slowest."
        return {name: Measure.missing("deg", reason) for name in ("knee", "hip", "elbow", "torso")}
    image = pose.image[near]
    shoulder, elbow, wrist, hip, knee, ankle = _camera_side(image)
    out = {}
    for name, ids in (("knee", (hip, knee, ankle)), ("hip", (shoulder, hip, knee)),
                      ("elbow", (shoulder, elbow, wrist)), ("torso", (shoulder, hip))):
        if float(np.median(image[:, ids, 2], axis=0).min()) < MIN_LANDMARK_SCORE:
            out[name] = Measure.missing("deg", "The camera could not see these joints clearly at that moment.")
            continue
        points = image[:, ids, :2]
        if name == "torso":
            trunk = points[:, 0] - points[:, 1]
            values = np.degrees(np.arctan2(np.abs(trunk[:, 0]), trunk[:, 1]))
        else:
            u, w = points[:, 0] - points[:, 1], points[:, 2] - points[:, 1]
            cosine = (u * w).sum(1) / np.maximum(np.linalg.norm(u, axis=1) * np.linalg.norm(w, axis=1), 1e-9)
            values = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
        value, scatter = value_at(pose.t[near], values, when)
        out[name] = Measure(value=float(np.clip(value, 0, 180)), unit="deg",
                            sigma=float(np.hypot(scatter, ANGLE_SYSTEMATIC_DEG)),
                            confidence=0.6 * float(image[:, ids, 2].mean()), basis=Basis.estimated)
    return out


def _depth(lift: Lift, pose: PoseTrack | None, when: float, scale) -> Measure:
    if lift != Lift.squat:
        return Measure.missing("m", "Depth is only measured for squats.")
    if scale is None:
        return Measure.missing("m", NO_SCALE)
    near = _posed(pose, when)
    if near.size == 0:
        return Measure.missing("m", "Your body was not tracked at the bottom of the squat.")
    image = pose.image[near]
    _, _, _, hip, knee, _ = _camera_side(image)
    if float(np.median(image[:, (hip, knee), 2], axis=0).min()) < MIN_LANDMARK_SCORE:
        return Measure.missing("m", "Your hip or knee was hidden at the bottom, often by the plates.")
    below, scatter = value_at(pose.t[near], (image[:, knee, 1] - image[:, hip, 1]) * scale[0], when)
    return Measure(value=below, unit="m", sigma=float(np.hypot(scatter, DEPTH_SYSTEMATIC_M)),
                   confidence=0.6 * float(image[:, (hip, knee), 2].mean()), basis=Basis.estimated)


def _set_metrics(windows, reps, fit: BarFit, scale, lost, coverage: float, hidden) -> SetMetrics:
    whole = [w for w in windows if w.outcome == RepOutcome.completed
             and not lost[w.concentric[0]:w.concentric[1] + 1].any()]
    measured = [r.mean_velocity for r in reps
                if r.outcome == RepOutcome.completed and r.mean_velocity.value is not None]
    best = max(measured, key=lambda m: m.value, default=None)
    few = "This needs at least two completed reps that were fully in view."
    loss = variability = Measure.missing("%", few)
    if len(whole) >= 2:
        speeds = [(_mean_velocity(fit, w), _spread(fit, *w.concentric, w.reach).mean) for w in whole]
        roms = np.array([_rise(fit, w) for w in whole])
        rom_sigma = float(np.median([_spread(fit, *w.concentric, w.reach).rise for w in whole]))
        loss = _velocity_loss(speeds, [fit.t[w.concentric[0]] for w in whole], hidden, coverage)
        cv = 100 * float(roms.std(ddof=1) / roms.mean())
        variability = Measure(value=cv, unit="%", basis=Basis.measured, confidence=coverage * (1 - 1 / len(roms)),
                              sigma=float(np.hypot(cv / np.sqrt(2 * (len(roms) - 1)), 100 * rom_sigma / roms.mean())))
    if best is None:
        best = Measure.missing("m/s", NO_SCALE if scale is None else "No completed rep was fully in view.")
    return SetMetrics(reps_detected=len(reps), velocity_loss=loss, best_mean_velocity=best,
                      rom_variability=variability, tracking_coverage=coverage)


def _velocity_loss(speeds: list[tuple[float, float]], starts: list[float], hidden, coverage: float) -> Measure:
    """Fastest against last completed rep. A rep that was out of view may have been either of them."""
    (top, top_sigma), (last, last_sigma) = max(speeds), speeds[-1]
    for a, b in hidden:
        if not (starts[0] < a and b < starts[-1]):
            return Measure.missing("%", f"The bar was out of view from {a:.1f} to {b:.1f} s, so your fastest or your "
                                   "last rep may be missing from the comparison.")
    error = 100 * last / top * float(np.hypot(top_sigma / top, last_sigma / last))
    confidence = float(np.clip(coverage * (1 - error / 50), 0, 1))
    caveat = None
    if hidden:
        # A rep hidden between two seen ones could have been faster than the fastest seen: allow for one more step
        # of the size that the seen reps differ by.
        error = float(np.hypot(error, 100 * np.std([s for s, _ in speeds]) / top))
        confidence *= 0.5
        caveat = "A rep in the middle of the set may have been out of view. This compares only the reps that were seen."
    return Measure(value=100 * (top - last) / top, unit="%", sigma=error, basis=Basis.measured,
                   confidence=confidence, reason=caveat)
