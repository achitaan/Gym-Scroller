"""Rep segmentation from signed displacement and velocity.

The bar height is reduced to alternating turning points. Squat and bench reps are "down from lockout, then up";
deadlift reps are "up from the floor". What happens after the rise decides the outcome.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from second_attempt.analysis.signal import runs
from second_attempt.analysis.trajectory import long_gaps
from second_attempt.contracts import Lift, RepOutcome, Trajectory

MIN_ROM_M = 0.12            # shortest full range we accept (big-arch bench); walkouts and reracks move less
MIN_ROM_PX = 25.0           # without a scale: below this a rep cannot be told from tracker drift
MIN_TURN_M = 0.03           # smallest reversal that counts as a turning point
TURN_FRACTION = 0.06        # the same, relative to the range of the clip
TURN_NOISES = 4.0           # smoothing halves the noise, so this is 8 sigma of the smoothed height
ROM_NOISES = 10.0           # a range that is under 10 sigma of the raw noise cannot be judged
MIN_ROM_FRACTION = 0.5      # a descent under half of the usual one is not a rep
COMPLETE_FRACTION = 0.85    # bar back within 15 % of where the descent started: lockout
LOCKOUT_FRACTION = 0.93     # between these two the bar may have been missed just short of lockout
NEAR_TOP_FRACTION = 0.25    # a rep has to start within this distance of the highest lockout
RECOVERY_FRACTION = 0.5     # a dip smaller than half of the rise belongs to the same grinding rep
EDGE_FRACTION = 0.07        # phase edges are searched in the first and last 7 % of the travel
CUT_FRACTION = 0.2          # faster than this at the edge of the view: part of the rise was not seen
CUT_LOOK_S = 0.2
STILL_FRACTION = 0.06       # slower than 6 % of the leg's peak speed counts as standing still
EDGE_NOISES = 8.0           # at the edge of the view the fit has samples on one side only and wiggles this much
MIN_DEADLIFT_ROM_M = 0.35   # a lone pull shorter than this may be a miss, so its outcome stays uncertain
LOCKOUT_HOLD_S = 0.5        # a pull held at the top this long was locked out


@dataclass(frozen=True)
class RepWindow:
    """Inclusive index ranges into the trajectory."""
    eccentric: tuple[int, int] | None
    concentric: tuple[int, int]
    outcome: RepOutcome
    confidence: float
    reach: tuple[int, int] = (0, 0)   # turning points around the rise: where its edges could be
    truncated: bool = False      # the bar was lost, or the clip ended, before the rise finished


def height_and_velocity(trajectory: Trajectory) -> tuple[np.ndarray, np.ndarray]:
    """Metres when calibrated, pixels otherwise."""
    if trajectory.y_m is not None and trajectory.v_mps is not None:
        return np.asarray(trajectory.y_m), np.asarray(trajectory.v_mps)
    y = np.asarray(trajectory.y_px)
    return y, np.gradient(y, np.asarray(trajectory.t)) if y.size > 1 else np.zeros(y.size)


def segment(trajectory: Trajectory, lift: Lift, noise_px: float = 0.0) -> list[RepWindow]:
    """``noise_px`` is the 1-sigma of one tracked height; reversals and reps have to stand clear of it."""
    t = np.asarray(trajectory.t)
    if t.size < 3:
        return []
    y, v = height_and_velocity(trajectory)
    calibrated = trajectory.y_m is not None
    lost = np.zeros(t.size, bool)
    for a, b in long_gaps(t, np.asarray(trajectory.tracked)):
        lost[a:b + 1] = True
    spread = float(np.ptp(y[~lost])) if (~lost).any() else 0.0
    noise = noise_px * float(np.ptp(y)) / max(float(np.ptp(trajectory.y_px)), 1e-9)
    min_rom = max(MIN_ROM_M if calibrated else MIN_ROM_PX, ROM_NOISES * noise)
    if spread < min_rom:
        return []
    turn = max(MIN_TURN_M if calibrated else MIN_ROM_PX / 4, TURN_FRACTION * spread, TURN_NOISES * noise)
    views = [(a, b) for a, b in runs(~lost) if b - a >= 3]
    parts = [turning_points(y[a:b + 1], turn) + a for a, b in views]

    legs = np.concatenate([np.diff(y[p]) for p in parts] or [np.zeros(0)])
    wanted = legs if lift == Lift.deadlift else -legs
    big = wanted[wanted >= max(min_rom, 0.5 * wanted.max(initial=0.0))]
    if big.size == 0:
        big = np.abs(legs)[np.abs(legs) >= min_rom]
    if big.size == 0:
        return []
    usual = float(np.median(big))
    windows: list[RepWindow] = []
    top = max((float(y[p].max()) for p in parts if p.size), default=0.0)
    for view, pivots in zip(views, parts, strict=True):
        found = (_pulls(y, v, pivots, usual, noise) if lift == Lift.deadlift else
                 _descend_and_press(y, v, pivots, usual, max(min_rom, MIN_ROM_FRACTION * usual), top))
        windows += [_check_view(w, t, y, view) for w in found]
    if lift == Lift.deadlift and len(windows) == 1:
        windows = [_judge_lone_pull(windows[0], t, y, calibrated)]
    return sorted(windows, key=lambda w: w.concentric[0])


def turning_points(y: np.ndarray, threshold: float) -> np.ndarray:
    """Indices of alternating extremes whose reversals exceed ``threshold`` (first and last extreme included)."""
    pivots: list[int] = []
    low = high = extreme = 0
    direction = 0
    for i in range(1, y.size):
        if direction == 0:
            low, high = (i if y[i] < y[low] else low), (i if y[i] > y[high] else high)
            if y[high] - y[low] >= threshold:
                direction = 1 if high > low else -1
                pivots.append(low if direction > 0 else high)
                extreme = i
        elif direction * (y[i] - y[extreme]) > 0:
            extreme = i
        elif direction * (y[extreme] - y[i]) >= threshold:
            pivots.append(extreme)
            direction, extreme = -direction, i
    if direction:
        pivots.append(extreme)
    return np.array(pivots, dtype=int)


def phase(y: np.ndarray, v: np.ndarray, a: int, b: int) -> tuple[int, int]:
    """Trim the still parts off the leg between turning points ``a`` and ``b``."""
    sign = 1.0 if y[b] >= y[a] else -1.0
    done = sign * (y[a:b + 1] - y[a]) / max(abs(y[b] - y[a]), 1e-9)
    speed = sign * v[a:b + 1]
    still = speed < STILL_FRACTION * max(float(speed.max()), 1e-9)
    half = int(np.argmax(done >= 0.5))         # search outward from the middle: at rest, noise crosses any level
    leave = int(np.max(np.flatnonzero(done[:half] <= EDGE_FRACTION), initial=0)) + 1
    arrive = half + int(np.argmax(done[half:] >= 1 - EDGE_FRACTION))
    before, after = np.flatnonzero(still[:leave + 1]), np.flatnonzero(still[arrive:])
    start = a + (int(before[-1]) if before.size else 0)
    end = a + (arrive + int(after[0]) if after.size else done.size - 1)
    return start, max(end, start + 1)


def _reach(pivots: np.ndarray, bottom: int, top: int) -> tuple[int, int]:
    return int(pivots[max(bottom - 1, 0)]), int(pivots[min(top + 1, pivots.size - 1)])


def _climb(y: np.ndarray, pivots: np.ndarray, k: int, goal: float) -> int:
    """Follow the rise that starts at pivot ``k``; small dips on the way to ``goal`` belong to the same rep.

    Returns the position in ``pivots`` of the top that ends the rep.
    """
    end = k + 1
    while end + 2 < pivots.size and y[pivots[end]] < goal:
        rise = y[pivots[end]] - y[pivots[k]]
        dip = y[pivots[end]] - y[pivots[end + 1]]
        if dip < RECOVERY_FRACTION * rise and y[pivots[end + 2]] > y[pivots[end]]:
            end += 2
        else:
            break
    return end


def _check_view(w: RepWindow, t: np.ndarray, y: np.ndarray, view: tuple[int, int]) -> RepWindow:
    """A rise that is already moving when the bar comes into view, or still moving when it is lost, was not seen
    whole. Its speed cannot be given, and a short rise is no evidence of a miss."""
    a, b = w.concentric
    step = max(min(round(CUT_LOOK_S / float(t[1] - t[0])), b - a), 1)
    climbs = y[a + step:b + 1] - y[a:b + 1 - step]          # over 0.2 s, because single edge samples are noisy
    moving = CUT_FRACTION * float(climbs.max())
    late, early = a <= view[0] + 1 and climbs[0] > moving, b >= view[1] - 1 and climbs[-1] > moving
    if not (late or early):
        return w
    outcome = RepOutcome.uncertain if early or w.outcome != RepOutcome.completed else w.outcome
    return replace(w, outcome=outcome, confidence=min(w.confidence, 0.5), truncated=True)


def _judge(y, pivots, end, reached, dips) -> tuple[RepOutcome, float, bool]:
    """Outcome from the share of the full range reached and from what the bar did next."""
    if reached >= COMPLETE_FRACTION:
        after = y[pivots[end + 1:]]
        halfway = y[pivots[end]] - RECOVERY_FRACTION * (y[pivots[end]] - y[pivots[end - 1]])
        if reached < LOCKOUT_FRACTION and after.size and after.max() < halfway:
            return RepOutcome.uncertain, 0.5, False       # just short of lockout, then down for good
        certainty = 0.7 + 0.25 * min((reached - COMPLETE_FRACTION) / 0.10, 1.0)
        return RepOutcome.completed, certainty - 0.2 * min(dips, 2), False
    if end + 1 >= pivots.size:
        return RepOutcome.uncertain, 0.3, True
    fell = (y[pivots[end]] - y[pivots[end + 1]]) / max(y[pivots[end]] - y[pivots[end - 1]], 1e-9)
    if fell < RECOVERY_FRACTION:
        return RepOutcome.uncertain, 0.4, False
    margin = min((COMPLETE_FRACTION - reached) / 0.25, 1.0)
    return RepOutcome.failed, 0.6 + 0.35 * margin, False


def _descend_and_press(y, v, pivots, usual, min_rom, top) -> list[RepWindow]:
    out: list[RepWindow] = []
    k = 0
    near_top = top - NEAR_TOP_FRACTION * usual
    first_rise = 0 if pivots.size > 1 and y[pivots[1]] > y[pivots[0]] else 1
    if first_rise + 1 < pivots.size and (first_rise == 0 or y[pivots[0]] < near_top):
        a, b = pivots[first_rise], pivots[first_rise + 1]
        if y[b] - y[a] >= COMPLETE_FRACTION * usual:      # the clip, or the view after a gap, starts mid-rep
            out.append(RepWindow(None, phase(y, v, a, b), RepOutcome.completed, 0.6,
                                 _reach(pivots, first_rise, first_rise + 1)))
    while k + 2 < pivots.size:
        a, bottom = pivots[k], pivots[k + 1]
        descent = y[a] - y[bottom]
        if descent < min_rom or y[a] < near_top:
            k += 1
            continue
        end = _climb(y, pivots, k + 1, y[bottom] + COMPLETE_FRACTION * descent)
        reached = (y[pivots[end]] - y[bottom]) / descent
        outcome, certainty, truncated = _judge(y, pivots, end, reached, (end - k - 2) // 2)
        out.append(RepWindow(phase(y, v, a, bottom), phase(y, v, bottom, pivots[end]), outcome, certainty,
                             _reach(pivots, k + 1, end), truncated))
        k = end
    return out


def _pulls(y, v, pivots, usual, noise) -> list[RepWindow]:
    out: list[RepWindow] = []
    floor = float(y[pivots].min()) if pivots.size else 0.0
    k = 0
    while k + 1 < pivots.size:
        a = pivots[k]
        if y[pivots[k + 1]] <= y[a] or y[a] > floor + NEAR_TOP_FRACTION * usual:
            k += 1
            continue
        end = _climb(y, pivots, k, y[a] + COMPLETE_FRACTION * usual)
        rise = y[pivots[end]] - y[a]
        if end + 1 >= pivots.size and rise < EDGE_NOISES * noise:
            break                                      # a wiggle at the end of the view, not the start of a pull
        outcome, certainty, truncated = _judge(y, pivots, end, rise / usual, (end - k - 1) // 2)
        lift_phase = phase(y, v, a, pivots[end])
        lowering = phase(y, v, pivots[end], pivots[end + 1]) if end + 1 < pivots.size else None
        out.append(RepWindow(lowering, lift_phase, outcome, certainty, _reach(pivots, k, end), truncated))
        k = end + 1
    return out


def _judge_lone_pull(w: RepWindow, t, y, calibrated) -> RepWindow:
    """With one pull there is no full rep to measure it against, so ask for a lockout hold or a plausible range."""
    held = t[w.eccentric[0] if w.eccentric else -1] - t[w.concentric[1]] >= LOCKOUT_HOLD_S
    long_enough = calibrated and y[w.concentric[1]] - y[w.concentric[0]] >= MIN_DEADLIFT_ROM_M
    if long_enough or (held and not calibrated):
        return RepWindow(w.eccentric, w.concentric, RepOutcome.completed, 0.8 if held and long_enough else 0.6, w.reach)
    return RepWindow(w.eccentric, w.concentric, RepOutcome.uncertain, 0.4, w.reach, w.truncated)
