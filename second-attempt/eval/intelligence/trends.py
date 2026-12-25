"""Trend verdicts, current strength and single-set max estimates against the truth."""

from __future__ import annotations

import math
from collections import Counter

import numpy as np
from second_attempt.contracts import Lift
from second_attempt.intelligence.progress import lift_progress
from second_attempt.intelligence.strength import e1rm

from .lifter import TEMPLATES, Lifter, schedule

WEEKS = 14
# weekly change of true strength, sessions a week, and what the log leaves out
LIFTERS: dict[str, dict] = {
    "flat": {"weekly": 0.0},
    "flat, once a week": {"weekly": 0.0, "per_week": 1.0},
    "flat, correlated days (0.6)": {"weekly": 0.0, "carry": 0.6},
    "flat, never logs RPE": {"weekly": 0.0, "rpe_missing": 1.0},
    "flat, two weeks off in the middle": {"weekly": 0.0, "layoff": 14},
    "rising 0.25% a week": {"weekly": 0.0025},
    "rising 0.5% a week": {"weekly": 0.005},
    "rising 0.5%, once a week": {"weekly": 0.005, "per_week": 1.0},
    "rising 1% a week": {"weekly": 0.01},
    "falling 0.5% a week": {"weekly": -0.005},
    "falling 1% a week": {"weekly": -0.01},
}


def one(name: str, seed: tuple[int, ...]) -> dict:
    setting = LIFTERS[name]
    rng = np.random.default_rng(seed)
    base, weekly = rng.uniform(80, 240), setting["weekly"]
    person = Lifter(
        rng,
        lambda d: base * (1 + weekly * d / 7),
        carry=setting.get("carry", 0.0),
        rpe_missing=setting.get("rpe_missing", 0.2),
    )
    days = schedule(rng, WEEKS, per_week=setting.get("per_week", 2.0))
    if off := setting.get("layoff"):
        days = [d for d in days if not 49 <= d < 49 + off]
    log = [person.session(d) for d in days]
    progress = lift_progress(log, TEMPLATES, Lift.squat, log[-1].start_time.date())
    now, slope = progress.current_e1rm, progress.slope_kg_per_week
    true_now = person.strength(days[-1])
    return {
        "verdict": progress.verdict.value,
        "error": now.value / true_now - 1,
        "covered": abs(now.value - true_now) <= 1.645 * now.sigma,
        "slope_covered": None if slope.value is None else abs(slope.value - base * weekly) <= 1.645 * slope.sigma,
    }


def summarise(rows: list[dict]) -> dict:
    counts = Counter(r["verdict"] for r in rows)
    slopes = [r["slope_covered"] for r in rows if r["slope_covered"] is not None]
    return {
        "lifters": len(rows),
        **{v: counts[v] / len(rows) for v in ("improving", "flat", "declining", "not_enough_data")},
        "current_max_bias_pct": 100 * float(np.mean([r["error"] for r in rows])),
        "current_max_mae_pct": 100 * float(np.mean([abs(r["error"]) for r in rows])),
        "current_max_90_covers": float(np.mean([r["covered"] for r in rows])),
        "slope_90_covers": float(np.mean(slopes)) if slopes else None,
    }


def single_sets(n: int, seed: int) -> dict[str, dict]:
    """e1RM of one set against the true max of that day, by reps, with and without a logged RPE."""
    out = {}
    for rated in (True, False):
        for reps in range(1, 11):
            rng = np.random.default_rng([seed, rated, reps])
            errors, covered, unusable = [], [], 0
            for _ in range(n):
                person = Lifter(rng, lambda d: 160.0, rpe_missing=0.0 if rated else 1.0, day_sd=0.0)
                logged = person.top_set(0, reps=reps)
                estimate = e1rm(logged.weight_kg, logged.reps, logged.rpe, to_failure=logged.type == "failure")
                if estimate.value is None:
                    unusable += 1
                    continue
                errors.append(estimate.value / 160 - 1)
                covered.append(abs(estimate.value - 160) <= 1.645 * estimate.sigma)
            out[f"{reps} rep{'s' * (reps > 1)}, {'RPE logged' if rated else 'no RPE'}"] = {
                "sets": n,
                "no_estimate": unusable / n,
                "bias_pct": 100 * float(np.mean(errors)),
                "rmse_pct": 100 * math.sqrt(float(np.mean(np.square(errors)))),
                "interval_90_covers": float(np.mean(covered)),
            }
    return out
