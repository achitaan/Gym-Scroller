"""Is the app's own number in a call right as often as it says? ``python -m eval.intelligence.calls``

A simulated lifter trains for some weeks, then plans sets from easy to hopeless around their true strength, not around
the app's estimate. The app sees only the log. The lifter's rep curve is not the one the app uses.
"""

from __future__ import annotations

import argparse
import math
import os
from concurrent.futures import ProcessPoolExecutor

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
from second_attempt.contracts import Lift
from second_attempt.intelligence.calls import Forecast, forecast

from .lifter import TEMPLATES, Lifter, at, schedule
from .platform_day import bins

# name: (weeks of training, share of sets without RPE, reps the lifter trains with)
LIFTERS = {
    "logs most RPEs, 12 weeks": (12, 0.2, (1, 2, 3, 4, 5, 6)),
    "logs most RPEs, 3 weeks": (3, 0.2, (1, 2, 3, 4, 5, 6)),
    "trains singles and doubles only": (12, 0.2, (1, 2)),
    "never logs RPE, 12 weeks": (12, 1.0, (1, 2, 3, 4, 5, 6)),
}
CALLS = 12  # per lifter


def one(name: str, seed: tuple[int, ...]) -> tuple[int, list[tuple[float, bool]]]:
    """How many calls the app declined, and its chance and the outcome for the others."""
    weeks, rpe_missing, reps_done = LIFTERS[name]
    rng = np.random.default_rng(seed)
    base, weekly = rng.uniform(80, 240), rng.uniform(-0.001, 0.005)
    person = Lifter(
        rng, lambda d: base * (1 + weekly * d / 7), day_sd=rng.uniform(0.01, 0.025), rpe_missing=rpe_missing,
        reps=reps_done,
    )
    days = schedule(rng, weeks)
    log = [person.session(d) for d in days]
    declined, pairs = 0, []
    for _ in range(CALLS):
        reps, reserve, day = int(rng.integers(1, 7)), rng.uniform(-2.5, 3), days[-1] + int(rng.integers(2, 8))
        weight = round(person.strength(day) * math.exp(-person.curve * (reps + reserve - 1)) / 2.5) * 2.5
        said = forecast(log, TEMPLATES, Lift.squat, weight, reps, at(day).date())
        if not isinstance(said, Forecast):
            declined += 1
            continue
        today = person.form(day) * (1 + rng.normal(0, 0.01))
        pairs.append((said.p_make, 1 + math.log(today / weight) / person.curve >= reps))
    return declined, pairs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lifters", type=int, default=400)
    parser.add_argument("--seed", type=int, default=20261225)
    args = parser.parse_args()
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 1)) as pool:
        for row, name in enumerate(LIFTERS):
            seeds = [(args.seed, 7, row, k) for k in range(args.lifters)]
            found = list(pool.map(one, [name] * args.lifters, seeds, chunksize=10))
            pairs = [pair for _, more in found for pair in more]
            p, made = np.array(pairs, float).T
            print(f"\n{name}: {len(pairs)} calls, {sum(n for n, _ in found)} declined")
            for label, b in bins(pairs).items():
                print(f"  {label:<12} {b['attempts']:>5} calls, said {b['predicted']:.0%}, made {b['made']:.0%}")
            print(f"  off by {100 * math.sqrt(np.mean((p - made) ** 2)):.0f} points; "
                  f"always saying {made.mean():.0%} would be off by {100 * made.std():.0f}")


if __name__ == "__main__":
    main()
