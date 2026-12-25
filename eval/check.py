"""CI gate: ``python -m eval.check [results.json]`` exits 1 when a result is worse than ``thresholds.json`` allows."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def lookup(results: dict, path: str):
    """Follow a path such as ``numeric/baseline/mean_velocity/mae``. A list is followed for every element."""
    value = results
    for key in path.split("/"):
        value = [v[key] for v in value] if isinstance(value, list) else value[key]
    return value


def failures(results: dict, thresholds: dict[str, dict[str, float]]) -> list[str]:
    problems = []
    for path, limit in thresholds.items():
        if path.startswith("pixels/") and results.get("pixels") is None:
            continue
        try:
            value = lookup(results, path)
        except (KeyError, TypeError):
            problems.append(f"{path}: missing from the results")
            continue
        values = value if isinstance(value, list) else [value]
        if any(v is None for v in values):
            problems.append(f"{path}: not measured")
            continue
        if "min" in limit and min(values) < limit["min"]:
            problems.append(f"{path}: {min(values)} is below {limit['min']}")
        if "max" in limit and max(map(abs, values)) > limit["max"]:
            problems.append(f"{path}: {max(values, key=abs)} is beyond {limit['max']}")
    return problems


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "results/results.json"
    results = json.loads(path.read_text())
    thresholds = json.loads((HERE / "thresholds.json").read_text())
    problems = failures(results, thresholds)
    skipped = results.get("pixels") is None
    for problem in problems:
        print(problem)
    print(f"{len(thresholds)} thresholds, {len(problems)} failed" + (", pixel level skipped" if skipped else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
