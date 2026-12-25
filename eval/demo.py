"""Render the synthetic demo clip and track it: ``python -m eval.demo``.

The bar in ``tracked_demo.json`` is what the server tracker read off the compressed pixels. The pose is not tracked: it
is the rig that drew the figure, and it is labelled ``synthetic-rig``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from second_attempt.contracts import Lift
from second_attempt.vision import track_video

from eval.render import Scene, render

ROOT = Path(__file__).resolve().parent.parent
CLIP = ROOT / "web/public/demo/squat-synthetic.webm"
TRACKED = ROOT / "api/second_attempt/demo/tracked_demo.json"
SCENE = Scene(name="demo", seed=4, reps=4, fail_last=True, first_velocity=0.44, velocity_decay=0.13, drift_m=0.008,
              drift_growth_m=0.010, hips_rise=0.55, crf=25, noise=2.0, shake_px=0.5, label="Synthetic clip")


def _rounded(value):
    """Five decimals: 0.01 mm on the pose, and half the file size."""
    if isinstance(value, float):
        return round(value, 5)
    if isinstance(value, dict):
        return {k: v if k == "metres_per_pixel" else _rounded(v) for k, v in value.items()}
    return [_rounded(v) for v in value] if isinstance(value, list) else value


def main() -> None:
    truth = render(SCENE, [CLIP, CLIP.with_suffix(".mp4")])
    tracked = track_video(CLIP, Lift.squat, model_dir=ROOT / "models")
    for frame in tracked.frames:
        k = int(np.argmin(np.abs(truth.t - frame.t)))
        frame.pose, frame.world = truth.pose_px[k], truth.world[k]
    tracked.pose_model = "synthetic-rig"
    TRACKED.parent.mkdir(parents=True, exist_ok=True)
    TRACKED.write_text(json.dumps(_rounded(tracked.model_dump(mode="json")), separators=(",", ":")))
    seen = sum(f.bar.x is not None for f in tracked.frames)
    print(f"{CLIP.name}: bar seen in {seen} of {len(tracked.frames)} frames")


if __name__ == "__main__":
    main()
