"""33-landmark lifter pose on a strided subset of frames, mapped to original pixels."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np

from second_attempt.contracts import Point2

from .decode import FrameStore

POSE_FILE = "pose_landmarker_full.task"
POSE_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/"
    "float16/latest/pose_landmarker_full.task"
)
SHOULDERS_WRISTS = [11, 12, 15, 16]


class PoseUnavailable(RuntimeError):
    """Message says how to enable pose."""


def find_pose_model(model_dir: Path) -> Path | None:
    path = model_dir / POSE_FILE
    return path if path.is_file() else None


def _crop(store: FrameStore, xy: np.ndarray, r: float) -> tuple[int, int, int, int]:
    """Area the lifter can occupy given the bar path: excludes most bystanders, adds resolution."""
    if not np.isfinite(xy).any() or r <= 0:
        return 0, 0, store.w, store.h
    x0, y0 = np.nanmin(xy, 0)
    x1, y1 = np.nanmax(xy, 0)
    return (
        int(max(0, x0 - 5.5 * r)),
        int(max(0, y0 - 6 * r)),
        int(min(store.w, x1 + 5.5 * r)),
        int(min(store.h, y1 + 8.5 * r)),
    )


def run_pose(
    store: FrameStore,
    xy: np.ndarray,
    r: float,
    model: Path,
    stride: int,
    progress: Callable[[float], None] | None = None,
) -> list[list[Point2] | None]:
    """xy: plate centre per frame in analysis px (NaN = unknown), used to pick the lifter."""
    try:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        landmarker = vision.PoseLandmarker.create_from_options(
            vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)),
                running_mode=vision.RunningMode.VIDEO,
                num_poses=2,
            )
        )
    except Exception as exc:  # ImportError, missing libEGL/libGLESv2, bad model file
        text = str(exc)
        hint = " Install the system packages libegl1 and libgles2." if "EGL" in text or "GLES" in text else ""
        raise PoseUnavailable(f"The pose model could not start ({text}).{hint}") from exc
    x0, y0, x1, y1 = _crop(store, xy, r)
    n = len(store)
    keys = sorted(set(range(0, n, max(1, stride))) | {n - 1})
    raw: dict[int, np.ndarray] = {}
    ref = np.array([np.nan, np.nan])
    last_ms = -1
    try:
        for k, i in enumerate(keys):
            img = np.ascontiguousarray(store.bgr(i)[y0:y1, x0:x1, ::-1])
            last_ms = max(last_ms + 1, round((store.t[i] - store.t[0]) * 1000))
            found = landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=img), last_ms)
            if np.isfinite(xy[i]).all():
                ref = xy[i]
            best, best_d = None, np.inf
            for person in found.pose_landmarks:
                p = np.array(
                    [
                        (q.x * (x1 - x0) + x0 - 0.5, q.y * (y1 - y0) + y0 - 0.5, q.visibility or 0.0)
                        for q in person
                    ]
                )
                d = (
                    np.hypot(*(p[SHOULDERS_WRISTS, :2] - ref).T).min() / max(r, 1)
                    if np.isfinite(ref).all()
                    else 0
                )
                if d < best_d:
                    best, best_d = p, d
            if best is not None and best_d < 4.5:  # the bar is in the lifter's hands or on the back
                raw[i] = best
            if progress and k % 10 == 0:
                progress(k / len(keys))
    finally:
        landmarker.close()
    return _fill(raw, keys, n, store)


def _fill(
    raw: dict[int, np.ndarray], keys: list[int], n: int, store: FrameStore
) -> list[list[Point2] | None]:
    out: list[list[Point2] | None] = [None] * n

    def points(p: np.ndarray, factor: float) -> list[Point2]:
        return [
            Point2(
                x=store.to_full(float(a)), y=store.to_full(float(b)), score=float(np.clip(c * factor, 0, 1))
            )
            for a, b, c in p
        ]

    for i, p in raw.items():
        out[i] = points(p, 1.0)
    for a, b in zip(keys, keys[1:], strict=False):
        if a in raw and b in raw:
            for i in range(a + 1, b):
                w = (store.t[i] - store.t[a]) / (store.t[b] - store.t[a])
                out[i] = points(raw[a] * (1 - w) + raw[b] * w, 0.8)
    return out
