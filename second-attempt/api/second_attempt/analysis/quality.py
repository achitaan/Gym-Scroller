"""What limits this clip, in words the lifter can act on."""
from __future__ import annotations

import numpy as np

from second_attempt.analysis.biomechanics import MIN_LANDMARK_SCORE, tracking_coverage
from second_attempt.analysis.signal import linear_trend, smooth
from second_attempt.contracts import Lift, QualityIssue, Rep, TrackedSet

SHORT_CLIP_S = 2.0            # shorter than one controlled rep with a moment of stillness
GOOD_COVERAGE, USABLE_COVERAGE = 0.85, 0.60
MIN_POSE_SHARE = 0.5
CAMERA_DRIFT_FRACTION = 0.10  # of torso length (~5 cm): more than a planted foot or a hip on a bench moves
OFF_AXIS_FRACTION = 0.45      # shoulder separation over torso length; about 0 side-on, about 0.75 from the front


# Shoulder to hip in metres. Adults are about 0.45 to 0.60; the margin allows for a plate that is closer to the
# camera than the body, and for foreshortening.
PLAUSIBLE_TORSO_M = (0.25, 0.75)
MAX_PLAUSIBLE_ROM_M = {Lift.squat: 1.0, Lift.bench: 0.7, Lift.deadlift: 0.95}   # beyond very tall lifters


def torso_pixels(tracked: TrackedSet) -> float | None:
    posed = [f.pose for f in tracked.frames if f.pose and len(f.pose) == 33]
    lengths = [np.hypot((p[11].x + p[12].x - p[23].x - p[24].x) / 2, (p[11].y + p[12].y - p[23].y - p[24].y) / 2)
               for p in posed if min(p[i].score for i in (11, 12, 23, 24)) >= MIN_LANDMARK_SCORE]
    return float(np.percentile(lengths, 90)) if len(lengths) >= 10 else None


def scale_problem(tracked: TrackedSet, reps: list[Rep]) -> QualityIssue | None:
    """A ring drawn on the hub instead of the rim gives a confident but wrong scale. Bodies have known sizes."""
    k = tracked.calibration.metres_per_pixel
    if tracked.calibration.method == "none" or not k:
        return None
    torso = torso_pixels(tracked)
    odd_body = torso is not None and not PLAUSIBLE_TORSO_M[0] <= torso * k <= PLAUSIBLE_TORSO_M[1]
    odd_rom = any((r.rom.value or 0) > MAX_PLAUSIBLE_ROM_M[tracked.lift] for r in reps)
    if not (odd_body or odd_rom):
        return None
    return QualityIssue(code="scale_implausible", severity="warn", message=(
        "The plate size you marked would make you or your range of motion an impossible size, so speeds in m/s are "
        "hidden. Film it again or re-mark the plate: the ring belongs on the outer edge, not the hub, and the plate "
        "diameter must match."))


def find_issues(tracked: TrackedSet, reps: list[Rep]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []

    def add(code, severity, message):
        issues.append(QualityIssue(code=code, severity=severity, message=message))

    frames = tracked.frames
    length = frames[-1].t - frames[0].t if frames else 0.0
    if length < SHORT_CLIP_S:
        add("short_clip", "blocking" if not reps else "warn",
            "The clip is very short. Start filming before you unrack and stop after the bar is still.")
    coverage = tracking_coverage(tracked)
    if coverage < GOOD_COVERAGE:
        add("low_coverage", "blocking" if coverage < USABLE_COVERAGE else "warn",
            f"The plate was visible in {100 * coverage:.0f}% of frames. "
            "Film from the side with nobody and nothing between the phone and the plate.")
    if tracked.calibration.method == "none" or not tracked.calibration.metres_per_pixel:
        add("no_scale", "warn", "There is no scale, so speeds in m/s are not shown. "
            "Mark the edge of a full-size plate (45 cm) to get them.")
    if not reps:
        add("no_reps", "blocking", "No rep was found. Keep the whole bar path in the frame "
            "and check that the right plate is selected.")

    posed = [f.pose for f in frames if f.pose and len(f.pose) == 33]
    if len(posed) < MIN_POSE_SHARE * max(len(frames), 1):
        add("no_pose", "info", "Your body was not tracked for most of the clip, so joint angles, depth and the "
            "3D view are missing. Step back until your whole body is in the frame.")
        return issues
    body = np.array([[(p.x, p.y, p.score) for p in pose] for pose in posed])
    shoulders, hips = body[:, 11:13, :2].mean(1), body[:, 23:25, :2].mean(1)
    torso = float(np.percentile(np.linalg.norm(shoulders - hips, axis=1), 90))
    if torso <= 0:
        return issues
    # The feet stay put in a squat or pull, the hips stay on the bench.
    anchors = body[:, 23:25] if tracked.lift == Lift.bench else body[:, 27:29]
    visible = anchors[..., 2].min(1) >= MIN_LANDMARK_SCORE
    if visible.sum() > 30:
        path = anchors[visible][..., :2].mean(1)
        clock = np.linspace(0, 1, path.shape[0])
        drift = max(abs(linear_trend(smooth(path[:, c], 15), clock)) for c in (0, 1))
        if drift > CAMERA_DRIFT_FRACTION * torso:
            add("camera_motion", "warn", "The camera or your stance moved during the set. "
                "Rest the phone on something solid; sideways bar path is less reliable here.")
    apart = float(np.median(np.linalg.norm(body[:, 11, :2] - body[:, 12, :2], axis=1)))
    if apart > OFF_AXIS_FRACTION * torso:
        add("off_axis", "warn", "The camera is not side-on. Place it level with the bar and square to the plate; "
            "angles and bar path are distorted from here.")
    return issues
