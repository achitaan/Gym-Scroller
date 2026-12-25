"""Run the whole evaluation: ``python -m eval.run --out eval/results``.

Seeds are fixed, so two runs on the same machine and library versions give the same numbers apart from timing.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import tempfile
from importlib.metadata import version
from pathlib import Path

import numpy as np
from second_attempt.vision import models_available

from eval import numeric, pixels
from eval.report import write_report

PACKAGES = ("numpy", "scipy", "opencv-python-headless", "onnxruntime")


def _rounded(value):
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return round(value, 5) if isinstance(value, float | np.floating) else value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--seed", type=int, default=20261225)
    parser.add_argument("--sets", type=int, default=40, help="simulated sets per lift and condition")
    parser.add_argument("--clips", type=int, default=1, help="rendered clips per scene")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--skip-pixels", action="store_true", help="needs neither models nor ffmpeg")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    results = {
        "config": {"seed": args.seed, "sets_per_lift": args.sets, "clips_per_scene": args.clips,
                   "python": platform.python_version(), "packages": {p: version(p) for p in PACKAGES}},
        "numeric": numeric.run(args.sets, args.seed),
        "pixels": None,
    }
    if not args.skip_pixels:
        if not models_available(pixels.MODELS):
            parser.error("the detector models are missing: run python scripts/fetch_models.py, or pass --skip-pixels")
        with tempfile.TemporaryDirectory() as folder:
            results["pixels"] = pixels.run(args.clips, args.seed, Path(folder), args.workers)
    results = _rounded(results)
    (args.out / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    (args.out / "report.md").write_text(write_report(results))
    print(f"Wrote {args.out / 'results.json'} and {args.out / 'report.md'}")


if __name__ == "__main__":
    main()
