"""What limits this clip, in words the lifter can act on."""
from __future__ import annotations

import numpy as np

from second_attempt.analysis.biomechanics import MIN_LANDMARK_SCORE, tracking_coverage
from second_attempt.analysis.pose import pose_track
from second_attempt.analysis.segmentation import starts_mid_rep
from second_attempt.analysis.signal import linear_trend
from second_attempt.analysis.trajectory import fit_bar, hidden_movement, travel
from second_attempt.contracts import Lift, QualityIssue, Rep, TrackedSet

SHORT_CLIP_S = 2.0            # shorter than one controlled rep with a moment of stillness
GOOD_COVERAGE, USABLE_COVERAGE = 0.85, 0.60
NOISY_TRACK = 0.017           # noise over bar travel; above it our simulated sticking heights are off by 5 % or more
MIN_POSE_SHARE = 0.5          # of the clip's time, whatever the rate at which pose ran
MIN_POSED_FRAMES = 10         # with 1 s of span: enough for a trend at 10 poses per second
MIN_DRIFT_SPAN_S = 1.0
CAMERA_DRIFT_FRACTION = 0.10  # of torso length (~5 cm): more than a planted foot or a hip on a bench moves
UPRIGHT_COSINE = 0.5          # feet to shoulders 60 degrees off vertical: the picture is turned, not the lifter
OFF_AXIS_FRACTION = 0.45      # shoulder separation over torso length; about 0 side-on, about 0.75 from the front


# Shoulder to hip in metres. Adults are about 0.45 to 0.60; the margin allows for a plate that is closer to the
# camera than the body, and for foreshortening.
PLAUSIBLE_TORSO_M = (0.25, 0.75)
MAX_PLAUSIBLE_ROM_M = {Lift.squat: 1.0, Lift.bench: 0.7, Lift.deadlift: 0.95}   # beyond very tall lifters


def torso_pixels(tracked: TrackedSet) -> float | None:
    posed = [f.pose for f in tracked.frames if f.pose and len(f.pose) == 33]
    lengths = [np.hypot((p[11].x + p[12].x - p[23].x - p[24].x) / 2, (p[11].y + p[12].y - p[23].y - p[24].y) / 2)
               for p in posed if min(p[i].score for i in (11, 12, 23, 24)) >= MIN_LANDMARK_SCORE]
    return float(np.percentile(lengths, 90)) if len(lengths) >= MIN_POSED_FRAMES else None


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
    fit = fit_bar(tracked)
    if fit is not None:
        for a, b in hidden_movement(tracked, fit):
            add("rep_hidden", "warn", f"The bar was out of view from {a:.1f} to {b:.1f} s, so a rep may be missing "
                "there. Keep people and rack posts out of the line between the phone and the plate.")
        if reps and starts_mid_rep(fit.t, fit.y, tracked.lift):
            add("rep_hidden", "warn", "The clip starts while the bar is already moving, so a rep may be missing at the "
                "start. Start filming before the first rep.")
        if reps and fit.noise > NOISY_TRACK * travel(fit.y):
            add("noisy_track", "warn", "The tracked plate position jitters a lot, so speeds and the sticking point are "
                "rough. Film closer, in better light, with the phone resting on something solid.")
    if tracked.calibration.method == "none" or not tracked.calibration.metres_per_pixel:
        add("no_scale", "warn", "There is no scale, so speeds in m/s are not shown. "
            "Mark the edge of a full-size plate (45 cm) to get them.")
    if not reps:
        add("no_reps", "blocking", "No rep was found. Keep the whole bar path in the frame "
            "and check that the right plate is selected.")

    pose = pose_track(tracked)
    if pose is None or pose.coverage < MIN_POSE_SHARE:
        fix = ("The body tracker could not load. Check your connection and read the clip again."
               if tracked.pose_model is None else "Step back until your whole body is in the frame.")
        add("no_pose", "info", "Your body was not tracked for most of the clip, so joint angles, depth and the "
            f"3D view are missing. {fix}")
        return issues
    body = pose.image
    shoulders, hips = body[:, 11:13, :2].mean(1), body[:, 23:25, :2].mean(1)
    torso = float(np.percentile(np.linalg.norm(shoulders - hips, axis=1), 90))
    if torso <= 0:
        return issues
    # Whatever the depth, the shoulders stay above the feet, or the lifter would fall over. (On a bench you lie down.)
    stance = shoulders - body[:, 27:29, :2].mean(1)
    upright = float(np.median(stance[:, 1] / np.maximum(np.linalg.norm(stance, axis=1), 1e-9)))
    if tracked.lift != Lift.bench and upright < UPRIGHT_COSINE:
        add("off_axis", "blocking", "The video looks turned on its side or upside down, so up and down are mixed up. "
            "Rotate the video and analyse it again.")
        return issues
    # The feet stay put in a squat or pull, the hips stay on the bench.
    anchors = body[:, 23:25] if tracked.lift == Lift.bench else body[:, 27:29]
    visible = anchors[..., 2].min(1) >= MIN_LANDMARK_SCORE
    clock = pose.t[visible]
    if clock.size >= MIN_POSED_FRAMES and np.ptp(clock) >= MIN_DRIFT_SPAN_S:
        path = anchors[visible][..., :2].mean(1)
        # The slope is a least-squares fit over the whole clip, so its error shrinks with the number of frames.
        drift = np.ptp(clock) * max(abs(linear_trend(path[:, c], clock)) for c in (0, 1))
        if drift > CAMERA_DRIFT_FRACTION * torso:
            add("camera_motion", "warn", "The camera or your stance moved during the set. "
                "Rest the phone on something solid; the horizontal bar path is less reliable here.")
    apart = float(np.median(np.linalg.norm(body[:, 11, :2] - body[:, 12, :2], axis=1)))
    if apart > OFF_AXIS_FRACTION * torso:
        add("off_axis", "warn", "The camera is not side-on. Place it level with the bar and square to the plate; "
            "angles and bar path are distorted from here.")
    return issues
