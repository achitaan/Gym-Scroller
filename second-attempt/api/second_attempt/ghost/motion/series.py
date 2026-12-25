"""Scale policy, raw-clock motion estimation, sampling and adapters to the shared vision hand-off."""
from __future__ import annotations

import math
from typing import Literal

import numpy as np

from second_attempt.contracts import BarSample, Calibration, Lift, TrackedFrame, TrackedSet
from second_attempt.ghost.contracts import (
    MAX_SIGMA_REL_FOR_METRES,
    OBSERVED,
    CameraReport,
    GhostFrame,
    GhostTrack,
    MotionSeries,
    PerspectiveReport,
    Scale,
    TrackState,
)
from second_attempt.ghost.motion.smoother import smooth

MAX_GAP_S = 0.25                    # sample() refuses to interpolate inside a longer gap
_DEFAULT_SIGMA_PX = 1.0             # used only when the tracker gave none; rescaled by the smoother
_MIN_PLATE_FRAMES = 5
_MAX_PLATE_SPREAD = 0.08            # robust relative spread of the plate size over the clip

Channel = Literal["x", "y", "vx", "vy", "ay", "sigma_pos", "sigma_v", "sigma_a"]


# ---------- scale ----------
def calibration_sufficient(cal: Calibration) -> tuple[bool, str]:
    """Is the calibration good enough to print metres? Second item is a user-readable reason."""
    if cal.method == "none":
        return False, "No scale: the plate size is unknown, so distances cannot be given in metres."
    mpp = cal.metres_per_pixel
    if mpp is None or not math.isfinite(mpp) or mpp <= 0:
        return False, "No scale: the plate could not be measured in this video."
    if cal.sigma_rel is None or not math.isfinite(cal.sigma_rel) or cal.sigma_rel < 0:
        return False, "The scale has no error estimate, so distances are not shown in metres."
    if cal.sigma_rel > MAX_SIGMA_REL_FOR_METRES:
        return False, (f"The scale is only known to ±{100 * cal.sigma_rel:.0f} %, "
                       f"worse than the {100 * MAX_SIGMA_REL_FOR_METRES:.0f} % needed for metres.")
    if cal.method == "plate_diameter":
        size = f"{100 * cal.plate_diameter_m:.0f} cm " if cal.plate_diameter_m else ""
        source = f"the {size}plate"
    else:
        source = "your manual calibration"
    return True, f"Metres from {source}, scale good to ±{100 * cal.sigma_rel:.1f} %."


def _plate_radius_px(track: GhostTrack) -> tuple[float, float] | None:
    """Median major semi-axis and its relative spread, or None when not reliable."""
    major = np.array([max(f.sx, f.sy) for f in track.frames
                      if f.state in OBSERVED and f.sx and f.sy and f.sx > 0 and f.sy > 0])
    if len(major) < _MIN_PLATE_FRAMES:
        return None
    med = float(np.median(major))
    q1, q3 = np.percentile(major, [25, 75])
    spread = max(1.4826 * float(np.median(np.abs(major - med))), float(q3 - q1) / 1.349) / med
    if spread > _MAX_PLATE_SPREAD:
        return None
    return med, max(spread, 0.01)


def build_scale(track: GhostTrack) -> Scale:
    ok, reason = calibration_sufficient(track.calibration)
    if ok:
        return Scale(unit="m", per_px=track.calibration.metres_per_pixel,
                     sigma_rel=track.calibration.sigma_rel, reason=reason)
    plate = _plate_radius_px(track)
    if plate is not None:
        return Scale(unit="plate", per_px=1.0 / (2.0 * plate[0]), sigma_rel=plate[1],
                     reason=reason + " Distances are in plate diameters instead.")
    return Scale(unit="px", per_px=1.0, sigma_rel=0.0,
                 reason=reason + " The plate size is not steady enough either, so distances are in pixels.")


# ---------- motion ----------
def observed_position(f: GhostFrame) -> tuple[float, float] | None:
    """Corrected centre of an OBSERVED frame; predicted and lost frames are never a measurement."""
    if f.state not in OBSERVED:
        return None
    x, y = (f.cx, f.cy) if f.cx is not None and f.cy is not None else (f.x, f.y)
    if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def build_motion(track: GhostTrack) -> MotionSeries:
    """Smoothed position, velocity and acceleration at every raw frame time.

    sigma_pos and sigma_v are the larger of the two axes; sigma_a is vertical (only ay is reported).
    Units are applied after smoothing in px, so the scale error stays separate in ``Scale``.
    Frames whose timestamp does not advance are skipped: they cannot carry a velocity.
    """
    scale = build_scale(track)
    frames, pos, last = [], [], -math.inf
    for f in track.frames:
        if not math.isfinite(f.t) or f.t <= last + 1e-6:
            continue
        frames.append(f)
        pos.append(observed_position(f))
        last = f.t
    seen_at = [k for k, p in enumerate(pos) if p is not None]
    if not seen_at:
        return MotionSeries(scale=scale, i=[], t=[], x=[], y=[], vx=[], vy=[], ay=[],
                            sigma_pos=[], sigma_v=[], sigma_a=[], observed=[])
    a, b = seen_at[0], seen_at[-1] + 1
    frames, pos = frames[a:b], pos[a:b]
    t = np.array([f.t for f in frames])
    seen = np.array([p is not None for p in pos])
    px = np.array([p[0] if p else 0.0 for p in pos])
    py = np.array([-p[1] if p else 0.0 for p in pos])                 # y-down px -> y-up
    r = np.array([f.sigma_px if f.sigma_px and math.isfinite(f.sigma_px) and f.sigma_px > 0
                  else _DEFAULT_SIGMA_PX for f in frames])
    r = np.maximum(r, 0.02)
    sx, sy = smooth(t, px, r, seen), smooth(t, py, r, seen)
    k = scale.per_px

    def out(v: np.ndarray) -> list[float]:
        return [float(q) for q in v]

    return MotionSeries(
        scale=scale, i=[f.i for f in frames], t=out(t),
        x=out((sx.p - sx.p[0]) * k), y=out((sy.p - sy.p.min()) * k),
        vx=out(sx.v * k), vy=out(sy.v * k), ay=out(sy.a * k),
        sigma_pos=out(np.maximum(sx.sp, sy.sp) * k), sigma_v=out(np.maximum(sx.sv, sy.sv) * k),
        sigma_a=out(sy.sa * k), observed=[bool(s) for s in seen])


def gaps(motion: MotionSeries, longer_than_s: float = MAX_GAP_S) -> list[tuple[float, float]]:
    """(last seen, next seen) times of stretches without an observation."""
    t = np.asarray(motion.t)[np.asarray(motion.observed, bool)]
    return [(float(p), float(q)) for p, q in zip(t[:-1], t[1:], strict=True) if q - p > longer_than_s]


def sample(motion: MotionSeries, t_raw: np.ndarray, channel: Channel) -> np.ndarray:
    """Look a channel up at raw media times. NaN outside the clip and inside gaps longer than 0.25 s.

    Velocities are looked up, never re-derived: safe to call with the times of a warped alignment.
    """
    tq = np.asarray(t_raw, dtype=float)
    if not motion.t:
        return np.full(tq.shape, np.nan)
    res = np.interp(tq, motion.t, getattr(motion, channel), left=np.nan, right=np.nan)
    res = np.where(np.isfinite(tq), res, np.nan)
    for p, q in gaps(motion):
        res = np.where((tq > p) & (tq < q), np.nan, res)
    return res


# ---------- shared hand-off ----------
def track_from_shared(tracked: TrackedSet) -> GhostTrack:
    """Shared TrackedSet -> GhostTrack. The shared type has no per-frame sigma, state or camera data."""
    frames = []
    for i, f in enumerate(tracked.frames):
        bar = f.bar
        ok = bar.score > 0 and bar.x is not None and bar.y is not None
        frames.append(GhostFrame(
            i=i, t=f.t, x=bar.x if ok else None, y=bar.y if ok else None,
            sx=bar.radius if ok else None, sy=bar.radius if ok else None, score=bar.score if ok else 0.0,
            state=TrackState.detected if ok else TrackState.lost,
            cx=bar.x if ok else None, cy=bar.y if ok else None, pose=f.pose))
    seen = sum(f.state in OBSERVED for f in frames)
    return GhostTrack(
        video=tracked.video, calibration=tracked.calibration,
        camera=CameraReport(compensated=False, max_shift_px=0.0, residual_px=0.0,
                            note="Not measured: imported from the shared tracker."),
        perspective=PerspectiveReport(corrected=False, method="none"),
        frames=frames, coverage=seen / len(frames) if frames else 0.0,
        bar_model=tracked.bar_model or "unknown", pose_model=tracked.pose_model)


def track_to_shared(track: GhostTrack, lift: Lift) -> TrackedSet:
    """GhostTrack -> shared TrackedSet. Predicted frames become "not seen": they are not observations.

    x/y stay the ORIGINAL image px. The shared limit of 7200 frames is enforced by its own contract.
    """
    frames = []
    for f in track.frames:
        ok = f.state in OBSERVED and f.x is not None and f.y is not None
        radius = max(f.sx, f.sy) if ok and f.sx and f.sy else None
        # score 0 means "not seen" in the shared contract, so an observed frame keeps a tiny score.
        bar = BarSample(x=f.x, y=f.y, radius=radius, score=max(f.score, 1e-3)) if ok else BarSample(
            x=None, y=None, score=0.0)
        frames.append(TrackedFrame(t=f.t, bar=bar, pose=f.pose))
    return TrackedSet(lift=lift, video=track.video, calibration=track.calibration, frames=frames,
                      pose_model=track.pose_model, bar_model=track.bar_model, runtime="ghost/server")
