"""Measure the tracker that people actually use: ``python -m eval.browser.run``.

Renders the scenes of ``eval.pixels`` once, plays every clip in Chromium through ``web/src/vision`` with an imperfect
tap on the plate, scores the resulting ``TrackedSet`` against the exact ground truth, then runs the same analysis the
server runs. Needs ffmpeg, node, the web packages and Playwright (``NODE_PATH`` may point at a global install).
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import subprocess
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import numpy as np
from second_attempt.analysis import analyse_set
from second_attempt.contracts import AnalyseRequest, TrackedSet

import eval.render as rendering
from eval.browser.report import write_report
from eval.metrics import Score
from eval.numeric import NOW
from eval.pixels import SCENES, score_clip
from eval.run import _rounded

HERE = Path(__file__).resolve().parent
# A thumb lands this far from the plate centre, in plate radii (standard deviation per axis).
TAP_SIGMA_RADII = 0.25


def scenes(seed: int) -> list[rendering.Scene]:
    """The same clips as ``eval.run --clips 1`` with this seed, so both reports describe the same videos."""
    pace = float(np.random.default_rng([seed, 0]).uniform(0.85, 1.15))
    return [replace(s, seed=seed, first_velocity=s.first_velocity * pace) for s in SCENES]


def clip_path(scene: rendering.Scene, cache: Path) -> Path:
    recipe = repr(sorted(asdict(scene).items())) + Path(rendering.__file__).read_text()
    return cache / f"{scene.name.replace(' ', '_').replace('/', '-')}_{sha256(recipe.encode()).hexdigest()[:12]}.mp4"


def _render(args: tuple[rendering.Scene, Path]) -> None:
    scene, path = args
    truth_path = path.with_suffix(".truth")
    if not (path.is_file() and truth_path.is_file()):
        truth = rendering.render(scene, [path])
        truth_path.write_bytes(pickle.dumps(truth))


def tap(truth: rendering.ClipTruth, scene: rendering.Scene, seed: int) -> dict[str, float]:
    offset = np.random.default_rng([seed, 1]).normal(0, TAP_SIGMA_RADII, 2) * truth.radius_px
    limit = 0.6 * truth.radius_px           # people aim at the middle; nobody taps the rim
    offset *= min(1.0, limit / float(np.hypot(*offset)))
    x, y = truth.centre_px[0] + offset
    return {"x": float(x), "y": float(y), "fps": min(scene.fps, 60.0)}


def steadied(truth: rendering.ClipTruth, scene: rendering.Scene) -> rendering.ClipTruth:
    """The same truth for a tracker that takes the camera's movement since the first frame out of its positions."""
    shake = rendering._shake(scene, len(truth.t), np.random.default_rng(scene.seed + 7))
    return replace(truth, centre_px=truth.centre_px - (shake - shake[0]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--cache", type=Path, default=Path("eval/data/browser"), help="rendered clips are kept here")
    parser.add_argument("--seed", type=int, default=20261225)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--port", type=int, default=8962)
    parser.add_argument("--web", type=Path, default=HERE.parent.parent / "web", help="another copy of web/ to compare")
    parser.add_argument("--rescore", action="store_true", help="score the tracks already in the cache, without a browser")
    parser.add_argument("--only", nargs="*", help="scene names")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)

    chosen = [s for s in scenes(args.seed) if not args.only or s.name in args.only]
    paths = [clip_path(s, args.cache).resolve() for s in chosen]
    with ProcessPoolExecutor(args.workers) as pool:
        list(pool.map(_render, zip(chosen, paths, strict=True)))

    truths = [pickle.loads(p.with_suffix(".truth").read_bytes()) for p in paths]   # written above, by this script
    jobs = [{"name": s.name, "video": str(p), "out": str(p.with_suffix(".tracked.json")),
             **tap(t, s, args.seed + [x.name for x in SCENES].index(s.name))}
            for s, p, t in zip(chosen, paths, truths, strict=True)]
    if not args.rescore:
        plan = args.cache / "jobs.json"
        plan.write_text(json.dumps(jobs))
        subprocess.run(["node", str(HERE / "track.cjs"), str(plan.resolve()), str(args.port), str(args.web.resolve())],
                       check=True)

    results = {"config": {"seed": args.seed, "tap_sigma_radii": TAP_SIGMA_RADII, "scenes": len(chosen),
                          "scenes_available": len(SCENES)}, "scenes": {}}
    for scene, truth, job in zip(chosen, truths, jobs, strict=True):
        answer = json.loads(Path(job["out"]).read_text())
        tracked = TrackedSet.model_validate(answer["tracked"])
        camera_removed = "camera movement removed" in tracked.bar_model
        clip = score_clip(tracked, steadied(truth, scene) if camera_removed else truth) | {
            "camera_movement_removed": camera_removed,
            "seconds_per_video_second": answer["seconds"] / tracked.video.duration_s,
            "tap_error_px": float(np.hypot(job["x"] - truth.centre_px[0][0], job["y"] - truth.centre_px[0][1])),
            "seed_score": answer["seed"]["score"],
        }
        analysis = analyse_set(AnalyseRequest(tracked=tracked), id="eval", now=NOW)
        score = Score()
        score.add(analysis, truth.sim)
        results["scenes"][scene.name] = {"clips": [clip], "end_to_end": score.summary(),
                                         "issues": [i.code for i in analysis.issues]}
        results["config"]["runtime"] = tracked.runtime
        results["config"]["tracker"] = tracked.bar_model.split(",")[0]
    results = _rounded(results)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "browser.json").write_text(json.dumps(results, indent=1) + "\n")
    (args.out / "browser.md").write_text(write_report(results))
    print(f"Wrote {args.out / 'browser.md'}")


if __name__ == "__main__":
    main()
