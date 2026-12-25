"""Server-side vision: a video file in, a ``TrackedSet`` out. The file is only read, never copied or kept."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..contracts import BarSample, Calibration, Lift, Point2, TrackedFrame, TrackedSet, VideoMeta
from .bar import PlateTracker, fuse, seen_mask
from .detector import Detection, PlateDetector, models_available
from .ingest import VideoError, iter_frames, probe

__all__ = ["VideoError", "models_available", "track_video"]

DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[3] / "models"
BAR_MODEL = "rf-detr-near-plate+lucas-kanade"
RUNTIME = "onnxruntime/cpu"
PLATE_TOLERANCE = 0.01          # a competition plate is 450 mm within a millimetre; gym bumpers vary by a few
BOX_BIAS = 0.02                 # systematic box size error, the largest seen on the rendered clips
FLOW_ONLY_SCORE = 0.8           # frames between two detections, relative to the weaker of the two


def track_video(path: str | Path, lift: Lift | str, *, plate_diameter_m: float = 0.45, seed: Point2 | None = None,
                seed_radius_px: float = 100.0, target_fps: float = 30.0, model_dir: str | Path = DEFAULT_MODEL_DIR,
                detector: PlateDetector | None = None) -> TrackedSet:
    """Track the near plate. ``seed`` (source pixels) picks one when several plates are in the shot.

    Pose is always None here: no 33-landmark model runs on the server, and the browser produces it anyway.
    Raises ``VideoError`` when the file cannot be read and ``FileNotFoundError`` when the models are absent.
    """
    if not 0.1 <= plate_diameter_m <= 0.6:
        raise ValueError("plate_diameter_m must be between 0.1 and 0.6")
    info = probe(path)
    tracker = PlateTracker(detector or PlateDetector(model_dir))
    scale = 1.0
    for frame in iter_frames(path, target_fps):
        if not tracker.observations:
            scale = frame.scale
            if seed is not None:
                tracker.seed = Detection(seed.x * scale, seed.y * scale, 2 * seed_radius_px * scale,
                                         2 * seed_radius_px * scale, 1.0)
        tracker.step(frame)
    observations = tracker.observations
    if not observations:
        raise VideoError("This video has no readable frames.")

    seen = seen_mask(observations)
    radii = np.array([np.nan if o.detection is None else o.detection.radius for o in observations])
    scores = np.array([np.nan if o.detection is None else o.detection.score for o in observations])
    calibration = Calibration(method="none", plate_diameter_m=plate_diameter_m)
    bars = [BarSample(x=None, y=None, score=0.0)] * len(observations)
    if seen.any():
        radius = float(np.nanmedian(radii))
        centre = fuse(observations, seen, radius)
        known = np.flatnonzero(np.isfinite(radii))
        frames = np.arange(len(observations))
        radius_at = np.interp(frames, known, _running_median(radii[known]))
        score_at = np.interp(frames, known, scores[known])
        bars = [BarSample(x=float(centre[k, 0] / scale), y=float(centre[k, 1] / scale),
                          radius=float(radius_at[k] / scale),
                          score=float(score_at[k] if np.isfinite(scores[k]) else FLOW_ONLY_SCORE * score_at[k]))
                if seen[k] else bars[k] for k in frames]
        spread = 1.4826 * float(np.nanmedian(np.abs(radii - radius))) / radius
        calibration = Calibration(
            method="plate_diameter", metres_per_pixel=plate_diameter_m / 2 / (radius / scale),
            sigma_rel=float(np.sqrt(PLATE_TOLERANCE**2 + BOX_BIAS**2 + spread**2)), plate_diameter_m=plate_diameter_m)

    times = np.array([o.t for o in observations])
    duration = float(times[-1])
    analysed = (len(times) - 1) / duration if duration > 0 else 0.0
    return TrackedSet(
        lift=Lift(lift), calibration=calibration, pose_model=None, bar_model=BAR_MODEL, runtime=RUNTIME,
        video=VideoMeta(width=info.width, height=info.height, fps=info.fps or analysed, duration_s=duration,
                        analysed_fps=analysed),
        frames=[TrackedFrame(t=o.t, bar=bar) for o, bar in zip(observations, bars, strict=True)])


def _running_median(values: np.ndarray, half: int = 4) -> np.ndarray:
    return np.array([np.median(values[max(0, i - half):i + half + 1]) for i in range(len(values))])
