"""Do personal tests find real effects, and how often do they find effects that are not there?"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy import stats
from second_attempt.contracts import (
    ExperimentStatus,
    FailurePattern,
    Lift,
    LoggedExercise,
    LoggedSet,
    TrendVerdict,
)
from second_attempt.intelligence.experiments import conclude, design, observe
from second_attempt.intelligence.progress import lift_progress
from tests.intelligence.video import analysis

from .lifter import PAUSED, TEMPLATES, Lifter, schedule

EFFECTS = (0.0, 0.025, 0.05)
ARMS = (4, 6, 8)
PLANNED = 6  # the arm length the app proposes
BASE_KG = 160.0
WEEKS = 9
# weekly change of true strength, lag-1 correlation of daily form, days off in the middle of the test
SCENARIOS: dict[str, dict] = {
    "steady": {},
    "rising 0.5% a week": {"weekly": 0.005},
    "correlated days (0.6)": {"carry": 0.6},
    "rising, large correlated swings": {"weekly": 0.005, "carry": 0.7, "day_sd": 0.03},
    "gains slow down before the test": {"weekly": 0.008, "levels_off": True},
    "test started because the log looked flat": {"weekly": 0.002, "only_flat": True},
    "three weeks off during the test": {"layoff": 24},
}

ALL_ARMS = ("steady", "rising 0.5% a week", "correlated days (0.6)")


def one(scenario: str, seed: tuple[int, ...], every_arm: bool = True) -> list[dict]:
    """One lifter, tested with every effect size and, where asked, every arm length."""
    setting = SCENARIOS[scenario]
    arms = ARMS if every_arm and scenario in ALL_ARMS else (PLANNED,)
    rng = np.random.default_rng(seed)
    weekly, layoff = setting.get("weekly", 0.0), setting.get("layoff", 0)
    change_day = 7 * WEEKS

    def usual(d: float) -> float:
        weeks = d / 7
        if setting.get("levels_off"):  # exponential approach: the same start, half the pace by the time of the test
            weeks = 13 * (1 - np.exp(-weeks / 13))
        return BASE_KG * (1 + weekly * weeks)

    for _ in range(40):
        person = Lifter(rng, usual, carry=setting.get("carry", 0.0), day_sd=setting.get("day_sd", 0.015))
        log = [person.session(d) for d in schedule(rng, WEEKS)]
        today = log[-1].start_time.date()
        progress = lift_progress(log, TEMPLATES, Lift.squat, today)
        if not setting.get("only_flat") or progress.verdict is TrendVerdict.flat:
            break
    now = log[-1].start_time
    film = analysis(FailurePattern.grind_sticking, day=today)
    draft = design(None if setting.get("only_flat") else film, progress, TEMPLATES, now, "test")
    if draft is None or draft.metric != "e1rm":
        return []
    added = {c.template_id: c.title for c in draft.changes}
    extra = [
        LoggedExercise(index=1, template_id=t, title=n, sets=[LoggedSet(index=0, weight_kg=60, reps=3)])
        for t, n in added.items()
        if t == PAUSED.id
    ]
    days = schedule(rng, 8, start=change_day)[: max(ARMS) + 2]
    if layoff:
        days = [d if i < 4 else d + layoff for i, d in enumerate(days)]
    state, out = rng.bit_generator.state, []
    swing = person._swing
    for effect in EFFECTS:
        rng.bit_generator.state, person._swing = state, swing

        def path(d: float, effect: float = effect) -> float:
            detrained = 1 - 0.05 * max(0.0, 1 - (d - days[4]) / 21) if layoff and d >= days[4] else 1.0
            return usual(d) * detrained * (1 + effect * (d > days[0]))

        person.strength = path
        later = [person.session(d, extra=extra) for d in days]
        for sessions in arms:
            running = draft.model_copy(
                update={"status": ExperimentStatus.running, "started_on": today, "sessions_per_arm": sessions}
            )
            read = observe(running, log + later, [], TEMPLATES)
            if read.status is not ExperimentStatus.ready_to_read:
                continue
            result = conclude(read)
            row = {"effect": effect, "sessions": sessions, "verdict": result.verdict.value}
            if result.effect.value is not None:
                true_kg = effect * usual((days[1] + days[sessions]) / 2)
                row |= {
                    "error": (result.effect.value - true_kg) / BASE_KG,
                    "sigma": result.effect.sigma / BASE_KG,
                    "covered": abs(result.effect.value - true_kg) <= _margin(result),
                }
            out.append(row)
    return out


def _margin(result) -> float:
    """Half width of the 90% interval the app prints, recomputed from the sigma it reports."""
    dof = result.n_baseline + result.n_intervention - 4
    return float(stats.t.ppf(0.95, dof)) * result.effect.sigma


def summarise(rows: list[dict]) -> dict:
    groups = defaultdict(list)
    for row in rows:
        groups[row["sessions"], row["effect"]].append(row)
    out = {}
    for (sessions, effect), found in sorted(groups.items()):
        sized = [r for r in found if "error" in r]
        share = {
            v: float(np.mean([r["verdict"] == v for r in found]))
            for v in ("supported", "not_supported", "inconclusive")
        }
        out[f"{sessions} sessions, {effect:.1%}"] = {
            "tests": len(found),
            **share,
            "interval_90_covers": float(np.mean([r["covered"] for r in sized])) if sized else None,
            "bias_pct": 100 * float(np.mean([r["error"] for r in sized])) if sized else None,
            "sigma_pct": 100 * float(np.mean([r["sigma"] for r in sized])) if sized else None,
        }
    return out
