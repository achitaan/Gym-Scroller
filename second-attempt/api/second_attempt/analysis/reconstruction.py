"""Monocular 3D replay from BlazePose world landmarks and the tracked bar. Depth is estimated, not measured."""
from __future__ import annotations

import numpy as np

from second_attempt.analysis.pose import JOINTS, POSE_BRIDGE_S, PoseTrack, pose_track
from second_attempt.analysis.signal import local_cubic, resample_to
from second_attempt.analysis.trajectory import scale_of
from second_attempt.contracts import Lift, Reconstruction, SkeletonFrame, TrackedSet, Trajectory

MAX_FPS, MAX_FRAMES = 30.0, 600     # enough for a smooth replay on a phone
MIN_POSE_SHARE = 0.5                # of the clip's time
MIN_VIEW_FRAMES = 5                 # a cubic through fewer posed frames would only follow their jitter
WRISTS, HIPS, ANKLES, FEET = [15, 16], [23, 24], [27, 28], [27, 28, 29, 30, 31, 32]
BONES = [(11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24), (23, 24), (23, 25), (25, 27),
         (24, 26), (26, 28), (27, 29), (29, 31), (27, 31), (28, 30), (30, 32), (28, 32), (0, 11), (0, 12)]
NOTE = ("Rebuilt from one camera. Side-to-side and up-down positions follow the video; depth is a model's estimate. "
        "Do not read joint distances toward the camera from this view.")


def reconstruct(tracked: TrackedSet, trajectory: Trajectory) -> Reconstruction | None:
    pose = pose_track(tracked)
    if pose is None or pose.world is None or pose.coverage < MIN_POSE_SHARE:
        return None
    first, last = tracked.frames[0].t, tracked.frames[-1].t
    count = int(min(len(tracked.frames), (last - first) * MAX_FPS + 1, MAX_FRAMES))
    ticks = np.linspace(first, last, max(count, 2))
    joints, image = _at_ticks(pose, ticks)
    known = ~np.isnan(joints[:, 0, 0])
    if not known.any():
        return None
    scale = scale_of(tracked)
    metres = scale[0] if scale else _scale_from_body(joints[known], image[known])
    joints = joints + _root(tracked.lift, joints, image, metres)[:, None, :]
    joints[..., 1] -= float(np.nanpercentile(joints[:, FEET, 1], 5))       # the floor is y = 0

    bar = np.full((ticks.size, 3), np.nan)
    if trajectory.t:
        clock, seen = np.asarray(trajectory.t), np.asarray(trajectory.tracked)
        x = resample_to(clock, np.asarray(trajectory.x_px), ticks)
        y = resample_to(clock, np.asarray(trajectory.y_px), ticks) - tracked.video.height
        frame = clock[1] - clock[0] if clock.size > 1 else 0.0
        visible = known & (resample_to(clock, seen.astype(float), ticks) > 0.5)
        visible &= (ticks >= clock[0] - frame) & (ticks <= clock[-1] + frame)
        bar[visible] = joints[:, WRISTS].mean(1)[visible]
        bar[visible, :2] += (np.stack([x, y], axis=1) - image[:, WRISTS].mean(1))[visible] * metres

    out = [SkeletonFrame(
        t=round(float(tick), 4),
        joints=[tuple(p) for p in np.round(joints[i], 4).tolist()] if known[i] else [None] * JOINTS,
        bar=None if np.isnan(bar[i, 0]) else tuple(np.round(bar[i], 4).tolist())) for i, tick in enumerate(ticks)]
    return Reconstruction(frames=out, bones=BONES, note=NOTE)


def _at_ticks(pose: PoseTrack, ticks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """World joints and image landmarks on the replay clock, smoothed and interpolated; NaN across longer gaps."""
    joints = np.full((ticks.size, JOINTS, 3), np.nan)
    image = np.full((ticks.size, JOINTS, 2), np.nan)
    has_world = ~np.isnan(pose.world[:, 0, 0])
    for view in pose.views:
        view = view[has_world[view]]
        if view.size < MIN_VIEW_FRAMES:
            continue
        t = pose.t[view]
        # Within half a bridge of the first or last posed frame the pose is held.
        inside = (ticks >= t[0] - POSE_BRIDGE_S / 2) & (ticks <= t[-1] + POSE_BRIDGE_S / 2)
        if not inside.any():
            continue
        flat = np.concatenate([pose.world[view], pose.image[view][..., :2]], axis=2).reshape(view.size, -1)
        smooth = local_cubic(t, flat, np.clip(ticks[inside], t[0], t[-1])).value.reshape(-1, JOINTS, 5)
        joints[inside], image[inside] = smooth[..., :3], smooth[..., 3:]
    return joints, image


def _scale_from_body(joints: np.ndarray, image: np.ndarray) -> float:
    """Metres per pixel implied by the body itself, for clips without a plate scale."""
    span = lambda a: np.linalg.norm(a[:, 11:29, :2] - a[:, 11:29, :2].mean(1, keepdims=True), axis=(1, 2))  # noqa: E731
    return float(np.median(span(joints) / np.maximum(span(image), 1e-6)))


def _root(lift: Lift, joints: np.ndarray, image: np.ndarray, metres: float) -> np.ndarray:
    """World landmarks are hip-centred, so the hips never move. Put the motion back.

    Standing lifts: the feet are planted, so the ankles are held at the origin. Bench: the hips barely move and
    their small motion is read from the image.
    """
    if lift != Lift.bench:
        return -joints[:, ANKLES].mean(1)
    hips = image[:, HIPS].mean(1)
    shift = np.zeros((joints.shape[0], 3))
    shift[:, :2] = (hips - np.nanmedian(hips, axis=0)) * metres
    return shift
