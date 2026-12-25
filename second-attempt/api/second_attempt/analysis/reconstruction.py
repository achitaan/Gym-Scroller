"""Monocular 3D replay from BlazePose world landmarks and the tracked bar. Depth is estimated, not measured."""
from __future__ import annotations

import numpy as np

from second_attempt.analysis.signal import MAX_BRIDGE_S, resample_to, smooth
from second_attempt.analysis.trajectory import scale_of
from second_attempt.contracts import Lift, Reconstruction, SkeletonFrame, TrackedSet, Trajectory

MAX_FPS, MAX_FRAMES = 30.0, 600     # enough for a smooth replay on a phone
MIN_POSE_SHARE = 0.5
SMOOTH_S = 0.17                     # world landmarks jitter by centimetres from frame to frame
WRISTS, HIPS, ANKLES, FEET = [15, 16], [23, 24], [27, 28], [27, 28, 29, 30, 31, 32]
BONES = [(11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24), (23, 24), (23, 25), (25, 27),
         (24, 26), (26, 28), (27, 29), (29, 31), (27, 31), (28, 30), (30, 32), (28, 32), (0, 11), (0, 12)]
NOTE = ("Rebuilt from one camera. Side-to-side and up-down positions follow the video; depth is a model's estimate. "
        "Do not read joint distances toward the camera from this view.")


def reconstruct(tracked: TrackedSet, trajectory: Trajectory) -> Reconstruction | None:
    frames = [f for f in tracked.frames if f.world and len(f.world) == 33 and f.pose and len(f.pose) == 33]
    if len(frames) < 3 or len(frames) < MIN_POSE_SHARE * len(tracked.frames):
        return None
    t = np.array([f.t for f in frames])
    joints = np.array([[(p.x, -p.y, -p.z) for p in f.world] for f in frames])
    image = np.array([[(p.x, -p.y) for p in f.pose] for f in frames])
    k = max(1, round(SMOOTH_S / max(float(np.median(np.diff(t))), 1e-3)))
    k += 1 - k % 2
    joints = _smooth_time(joints, k)
    image = _smooth_time(image, k)
    scale = scale_of(tracked)
    metres = scale[0] if scale else _scale_from_body(joints, image)
    joints = joints + _root(tracked.lift, joints, image, metres)[:, None, :]
    joints[..., 1] -= float(np.percentile(joints[:, FEET, 1], 5))       # the floor is y = 0

    bar = np.full((t.size, 3), np.nan)
    if trajectory.t:
        clock, seen = np.asarray(trajectory.t), np.asarray(trajectory.tracked)
        x = resample_to(clock, np.asarray(trajectory.x_px), t)
        y = resample_to(clock, np.asarray(trajectory.y_px), t) - tracked.video.height
        visible = resample_to(clock, seen.astype(float), t) > 0.5
        frame = clock[1] - clock[0] if clock.size > 1 else 0.0
        visible &= (t >= clock[0] - frame) & (t <= clock[-1] + frame)
        offset = np.stack([x, y], axis=1) - image[:, WRISTS].mean(1)
        hands = joints[:, WRISTS].mean(1)
        bar[visible] = hands[visible]
        bar[visible, :2] += offset[visible] * metres

    first, last = tracked.frames[0].t, tracked.frames[-1].t
    count = int(min(len(tracked.frames), (last - first) * MAX_FPS + 1, MAX_FRAMES))
    ticks = np.linspace(first, last, max(count, 2))
    nearest = np.abs(t[:, None] - ticks[None, :]).argmin(0)
    out = []
    for tick, i in zip(ticks, nearest, strict=True):
        known = abs(t[i] - tick) <= MAX_BRIDGE_S / 2
        out.append(SkeletonFrame(
            t=round(float(tick), 4),
            joints=[tuple(p) for p in np.round(joints[i], 4).tolist()] if known else [None] * 33,
            bar=tuple(np.round(bar[i], 4).tolist()) if known and not np.isnan(bar[i, 0]) else None))
    return Reconstruction(frames=out, bones=BONES, note=NOTE)


def _smooth_time(a: np.ndarray, k: int) -> np.ndarray:
    flat = a.reshape(a.shape[0], -1)
    return np.stack([smooth(flat[:, c], k) for c in range(flat.shape[1])], axis=1).reshape(a.shape)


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
    shift[:, :2] = (hips - np.median(hips, axis=0)) * metres
    return shift
