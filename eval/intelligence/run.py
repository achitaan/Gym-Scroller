"""Simulated lifters with known truth: ``python -m eval.intelligence.run --out eval/results``.

Seeds are fixed, so two runs with the same library versions give the same numbers.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
from concurrent.futures import ProcessPoolExecutor
from importlib.metadata import version
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # small matrices: threads only get in each other's way

from eval.intelligence import briefs, platform_day, tests_of_one, trends
from eval.intelligence.report import write_report
from eval.run import _rounded

SEEDS = (20261225, 7001)


def _tests(pool: ProcessPoolExecutor, lifters: int, seed: int, every_arm: bool) -> dict:
    out = {}
    for row, name in enumerate(tests_of_one.SCENARIOS):
        seeds = [(seed, 1, row, k) for k in range(lifters)]
        found = pool.map(tests_of_one.one, [name] * lifters, seeds, [every_arm] * lifters, chunksize=5)
        out[name] = tests_of_one.summarise([r for rows in found for r in rows])
    return out


def _trends(pool: ProcessPoolExecutor, lifters: int, seed: int) -> dict:
    return {
        name: trends.summarise(
            list(pool.map(trends.one, [name] * lifters, [(seed, 2, row, k) for k in range(lifters)], chunksize=5))
        )
        for row, name in enumerate(trends.LIFTERS)
    }


def _meets(pool: ProcessPoolExecutor, lifters: int, seed: int) -> dict:
    out = {"from_estimate": platform_day.from_estimate(lifters, seed)}
    for label, missing in (("from_log", 0.2), ("from_log_without_rpe", 1.0)):
        found = pool.map(
            platform_day.one_from_log, [(seed, 5, k) for k in range(lifters)], [missing] * lifters, chunksize=5
        )
        out[label] = platform_day.bins([pair for pairs in found for pair in pairs])
    return out | {"rules": platform_day.rules(lifters, seed)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--lifters", type=int, default=160, help="simulated lifters per row; the second seed uses half")
    parser.add_argument("--histories", type=int, default=300, help="training logs given to the coach")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results: dict = {
        "config": {
            "seeds": list(SEEDS),
            "lifters": args.lifters,
            "histories": args.histories,
            "python": platform.python_version(),
            "packages": {p: version(p) for p in ("numpy", "scipy")},
        }
    }
    with ProcessPoolExecutor(args.workers) as pool:
        for key, seed, lifters in (("main", SEEDS[0], args.lifters), ("confirm", SEEDS[1], args.lifters // 2)):
            results[key] = {
                "tests": _tests(pool, lifters, seed, every_arm=key == "main"),
                "trends": _trends(pool, lifters, seed),
                "single_sets": trends.single_sets(3 * lifters, seed),
                "meet": _meets(pool, lifters, seed),
                "coach": briefs.run(args.histories if key == "main" else args.histories // 3, seed, pool.map),
            }
    results = _rounded(results)
    (args.out / "intelligence.json").write_text(json.dumps(results, indent=1) + "\n")
    (args.out / "intelligence.md").write_text(write_report(results))
    print(f"Wrote {args.out / 'intelligence.json'} and {args.out / 'intelligence.md'}")


if __name__ == "__main__":
    main()
