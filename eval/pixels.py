"""Level 2: rendered video through the server tracker and then the analysis."""
from __future__ import annotations

import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import cache
from pathlib import Path

import numpy as np
from second_attempt.analysis import analyse_set
from second_attempt.contracts import AnalyseRequest, Lift, TrackedSet
from second_attempt.vision import track_video
from second_attempt.vision.detector import PlateDetector

from eval.metrics import Score
from eval.numeric import NOW
from eval.render import ClipTruth, Scene, render

MODELS = Path(__file__).resolve().parent.parent / "models"
HIDDEN = 0.5                    # less than half of the plate face showing: the tracker is allowed to report nothing
WRONG_RADII = 0.25              # a reported centre further off than this is on something else

BASE = Scene(reps=2, fail_last=True, velocity_decay=0.12, hips_rise=0.4)
BLUE, BLACK = (150, 84, 36), (44, 42, 42)
SCENES = [
    replace(BASE, name="clean"),
    replace(BASE, name="60 fps", fps=60.0),
    replace(BASE, name="black plate", plate_bgr=BLACK),
    replace(BASE, name="dim and noisy", dim=0.45, noise=9.0),
    replace(BASE, name="heavy compression", crf=38),
    replace(BASE, name="motion blur 1/30 s", exposure_s=1 / 30, first_velocity=0.7),
    replace(BASE, name="shaky hands", shake_px=4.0),
    replace(BASE, name="plate small in shot", metres_per_pixel=0.0042),
    replace(BASE, name="camera 25 degrees off", yaw_deg=25.0),
    replace(BASE, name="rack upright in front", upright=True),
    replace(BASE, name="person walks past", passer=True),
    replace(BASE, name="plates stored behind", spare_plates=True, plate_bgr=BLUE),
]


@cache
def _detector() -> PlateDetector:
    return PlateDetector(MODELS, threads=1)


def score_clip(tracked: TrackedSet, truth: ClipTruth) -> dict:
    index = np.array([int(np.argmin(np.abs(truth.t - f.t))) for f in tracked.frames])
    seen = np.array([f.bar.x is not None for f in tracked.frames])
    centre = np.array([[f.bar.x or np.nan, f.bar.y or np.nan] for f in tracked.frames], float)
    error = centre - truth.centre_px[index]
    distance = np.hypot(*error.T)
    wrong = seen & (distance > WRONG_RADII * truth.radius_px)
    good = seen & ~wrong
    visible = truth.visible[index] >= HIDDEN
    offset = np.nanmedian(error[good], axis=0) if good.any() else np.zeros(2)
    scale = tracked.calibration.metres_per_pixel
    true_scale = truth.sim.metres_per_pixel
    return {
        "frames": len(seen),
        "coverage_when_visible": float((seen & visible).sum() / visible.sum()),
        "frames_hidden": int((~visible).sum()),
        "reported_while_hidden": int((seen & ~visible).sum()),
        "wrong_object_frames": int(wrong.sum()),
        "centre_rmse_px": float(np.sqrt(np.mean(distance[good] ** 2))) if good.any() else None,
        "centre_jitter_px": float(np.sqrt(np.mean(np.sum((error[good] - offset) ** 2, 1)))) if good.any() else None,
        "scale_error_pct": None if scale is None else 100 * (scale / true_scale - 1),
        "scale_sigma_pct": None if scale is None else 100 * tracked.calibration.sigma_rel,
    }


def _job(args: tuple[Scene, Path]) -> tuple[str, dict, object, object]:
    scene, folder = args
    path = folder / f"{scene.name.replace(' ', '_').replace('/', '-')}_{scene.seed}.mp4"
    truth = render(scene, [path])
    started = time.perf_counter()
    tracked = track_video(path, Lift.squat, detector=_detector(), target_fps=min(scene.fps, 60.0))
    seconds = time.perf_counter() - started
    path.unlink()
    clip = score_clip(tracked, truth) | {"seconds_per_video_second": seconds / tracked.video.duration_s}
    return scene.name, clip, analyse_set(AnalyseRequest(tracked=tracked), id="eval", now=NOW), truth.sim


def run(clips_per_scene: int, seed: int, folder: Path, workers: int) -> dict[str, dict]:
    jobs = []
    for scene in SCENES:
        for k in range(clips_per_scene):
            rng = np.random.default_rng([seed, k])
            jobs.append((replace(scene, seed=seed + 100 * k,
                                 first_velocity=scene.first_velocity * float(rng.uniform(0.85, 1.15))), folder))
    clips: dict[str, list[dict]] = {}
    scores: dict[str, Score] = {}
    with ProcessPoolExecutor(workers) as pool:
        for name, clip, analysis, truth in pool.map(_job, jobs):
            clips.setdefault(name, []).append(clip)
            scores.setdefault(name, Score()).add(analysis, truth)
            print(f"{name}: done", flush=True)
    return {name: {"clips": clips[name], "end_to_end": scores[name].summary()} for name in clips}
