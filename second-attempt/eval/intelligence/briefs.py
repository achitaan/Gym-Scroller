"""Many different training logs through the coach. Every brief must keep the promises listed in ``broken_rules``."""

from __future__ import annotations

import re
from collections import Counter
from datetime import timedelta

import numpy as np
from second_attempt.contracts import (
    CoachBrief,
    ExerciseTemplate,
    ExperimentStatus,
    FailurePattern,
    Lift,
    LoggedExercise,
    LoggedSet,
    Workout,
)
from second_attempt.intelligence.coach import brief
from second_attempt.intelligence.experiments import conclude, design, observe
from second_attempt.intelligence.progress import lift_progress
from tests.intelligence.video import analysis

from .lifter import BARBELL, LB, PAUSED, TEMPLATES, Lifter, at, schedule

RUN = ExerciseTemplate(id="RUN", title="Running", type="distance_duration", equipment="none")
PULLDOWN = ExerciseTemplate(id="LP", title="Lat Pulldown (Cable)", type="weight_reps", equipment="machine")
ALL_TEMPLATES = [*TEMPLATES, RUN, PULLDOWN]
KINDS = (
    "empty",
    "one workout",
    "running only",
    "no barbell lifts",
    "one lift",
    "three lifts",
    "pound plates",
    "layoff",
    "back from a layoff",
    "volume spike",
    "one lift dropped",
    "every two weeks",
    "test proposed",
    "test running",
    "test running, layoff",
    "test running, workout deleted",
    "video test, first half",
    "test ready",
    "test finished",
    "test abandoned",
)
ACTIONS = {"open_film": "film", "open_experiment": "experiment", "open_meet": "meet", "none": None}


def _simple(template: ExerciseTemplate, d: int, sets: list[LoggedSet]) -> Workout:
    return Workout(
        id=f"{template.id}-{d}",
        title="Training",
        start_time=at(d),
        exercises=[LoggedExercise(index=0, template_id=template.id, title=template.title, sets=sets)],
    )


def history(kind: str, rng: np.random.Generator) -> tuple[list[Workout], int]:
    """A log and the day on which the coach is asked."""
    if kind == "empty":
        return [], 0
    weeks = int(rng.integers(3, 20)) if not kind.startswith("test") else 10
    if kind == "one workout":
        weeks = 0
    if kind == "running only":
        days = schedule(rng, weeks)
        return [_simple(RUN, d, [LoggedSet(index=0, distance_m=5000, duration_s=1500)]) for d in days], days[-1]
    per_week = {"every two weeks": 0.5, "one lift": float(rng.choice([1, 2, 3]))}.get(kind, 1.5)
    lifts = {"one lift": [Lift(rng.choice(list(Lift)))], "no barbell lifts": []}.get(kind, list(Lift))
    log = []
    for i, lift in enumerate(lifts):
        base, weekly = rng.uniform(60, 240), rng.choice([-0.01, 0, 0, 0.003, 0.01])
        person = Lifter(
            rng,
            lambda d, b=base, w=weekly: b * (1 + w * d / 7),
            lift=lift,
            rpe_missing=float(rng.choice([0, 0.2, 1])),
            plate_kg=5 * LB if kind == "pound plates" else 2.5,
        )
        days = schedule(rng, max(weeks, 1), start=i, per_week=per_week) or [i]
        if kind == "one workout":
            days = days[:1]
        if kind == "one lift dropped" and lift is Lift.squat:
            days = [d for d in days if d < 7 * weeks - 28] or [0]
        log += [person.session(d) for d in days]
        if kind == "one workout":
            break
    if kind == "no barbell lifts":
        gain = rng.choice([-0.5, 0, 0.7])
        log = [
            _simple(
                PULLDOWN,
                d,
                [LoggedSet(index=i, weight_kg=max(5, 60 + gain * d / 7 + rng.normal(0, 1)), reps=8) for i in range(3)],
            )
            for d in schedule(rng, weeks)
        ]
    log.sort(key=lambda w: w.start_time)
    last = (log[-1].start_time - at(0)).days
    if kind == "volume spike":
        log += [
            _simple(PULLDOWN, last + d, [LoggedSet(index=i, weight_kg=50, reps=10) for i in range(16)])
            for d in (1, 2, 3)
        ]
        return log, last + 4
    away = int(rng.integers(14, 220))
    if kind == "back from a layoff":
        return [*log, person.session(last + away)], last + away + 1
    return log, last + (away if kind == "layoff" else int(rng.integers(0, 4)))


def case(k: int, seed: int) -> tuple[str, dict]:
    kind, rng = KINDS[k % len(KINDS)], np.random.default_rng([seed, 4, k])
    log, today = history(kind, rng)
    analyses, experiments = [], []
    if kind.startswith("test") or kind == "video test, first half":
        lift = Lift.squat
        film = analysis(
            FailurePattern(rng.choice(["grind_sticking", "load_jump", "fatigue_decay"])),
            id="old",
            day=at(today).date(),
            lift=lift,
        )
        progress = None if kind.startswith("video") else lift_progress(log, ALL_TEMPLATES, lift, at(today).date())
        exp = design(film, progress, ALL_TEMPLATES, at(today), "e1")
        analyses.append(film)
        if exp and "proposed" not in kind:
            began = at(today).date()
            exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": began})
            done = (
                0
                if kind.startswith("video")
                else 10
                if "ready" in kind or "finished" in kind
                else int(rng.integers(0, 6))
            )
            person = Lifter(rng, lambda d: 150.0 * (1 - 0.01 * d / 7 * (k % 3 == 0)))
            paused = LoggedExercise(
                index=1, template_id=PAUSED.id, title=PAUSED.title, sets=[LoggedSet(index=0, weight_kg=100, reps=3)]
            )
            log += [person.session(today + 3 * (i + 1), extra=[paused]) for i in range(done)]
            today += 3 * done
            exp = observe(exp, log, analyses, ALL_TEMPLATES)
            if "layoff" in kind:
                today += int(rng.integers(14, 60))
            if "deleted" in kind and log:
                log = log[:-1]
            if "finished" in kind:
                exp = exp.model_copy(update={"status": ExperimentStatus.concluded, "result": conclude(exp)})
            if "abandoned" in kind:
                exp = exp.model_copy(update={"status": ExperimentStatus.abandoned})
        experiments = [exp] if exp else []
    if log and rng.random() < 0.4:
        analyses.append(
            analysis(
                FailurePattern(rng.choice(list(FailurePattern))),
                id="new",
                day=at(today).date(),
                likelihood=float(rng.uniform(0.1, 0.8)),
                blocking=bool(rng.random() < 0.2),
                lift=Lift(rng.choice(list(Lift))),
            )
        )
    if log and rng.random() < 0.3:
        for i in range(2):
            missed = LoggedSet(index=0, weight_kg=200, reps=0)
            log.append(
                _simple(BARBELL[Lift.bench], max(0, today - 2 * i), [missed]).model_copy(update={"id": f"miss-{i}"})
            )
    now = at(today, hour=20)
    progress = {lift: lift_progress(log, ALL_TEMPLATES, lift, now.date()) for lift in Lift}
    result = brief(log, ALL_TEMPLATES, progress, analyses, experiments, now)
    active = any(e.status in ("running", "ready_to_read") for e in experiments)
    return kind, {"brief": result, "broken": broken_rules(result, log, analyses, experiments, active, now)}


def broken_rules(b: CoachBrief, log, analyses, experiments, active: bool, now) -> list[str]:
    recs, broken = b.recommendations, []

    def rule(name: str, holds: bool) -> None:
        if not holds:
            broken.append(name)

    rule(
        "one to three recommendations, in order",
        [r.priority for r in recs] == list(range(1, len(recs) + 1)) and 1 <= len(recs) <= 3,
    )
    rule(
        "action fits the advice",
        all(r.action in ACTIONS and ACTIONS[r.action] in (None, r.kind, "experiment") for r in recs)
        and not any(r.experiment and r.action != "open_experiment" for r in recs),
    )
    known = (
        {f"workout:{w.id}" for w in log}
        | {f"analysis:{a.id}" for a in analyses}
        | {f"experiment:{e.id}" for e in experiments}
    )
    rule(
        "evidence points at a record that exists",
        all(e.ref in known or (e.ref or "").startswith("rep:") for r in recs for e in r.evidence),
    )
    drafts = [r for r in recs if r.experiment]
    rule("no second test while one is running", not (active and drafts) and len(drafts) <= 1)
    text = {r.id: " ".join([r.title, r.body, *r.limits, *(e.text for e in r.evidence)]) for r in recs}
    away = "coming back" in " ".join([b.headline, *text.values()]) or any(r.id.startswith("layoff") for r in recs)
    rule(
        "nothing heavy or new while coming back from a break",
        not away
        or not any(r.experiment or r.kind in ("film", "deload", "meet") or r.id.startswith("running") for r in recs),
    )
    spike = any(r.id.startswith("spike") for r in recs)
    rule("no extra work while volume has jumped", not spike or not (drafts or "Add one set" in " ".join(text.values())))
    advice = Counter(r.lift for r in recs if r.lift and r.id.split("-")[0] not in ("layoff", "spike", "log_rpe"))
    rule("one instruction per lift", all(n == 1 for n in advice.values()))
    trained = {
        lift: max((w.start_time for w in log for e in w.exercises if e.template_id == t.id), default=None)
        for lift, t in BARBELL.items()
    }
    rule(
        "no trend advice for a lift you stopped training",
        not any(
            r.id.split("-")[0] in ("keep_going", "stall", "declining")
            and trained[r.lift]
            and now - trained[r.lift] > timedelta(days=22)
            for r in recs
        ),
    )
    everything = " ".join([b.headline, *b.steps, *text.values()])
    rule(
        "singular and plural",
        not re.search(
            r"\b1 (more )?(sessions|sets|workouts|days|weeks|reps)\b|(?<![\d.])\b([02-9]|\d\d+) (more )?(session|workout|day|week)\b",
            everything,
        ),
    )
    return broken


def run(cases: int, seed: int, mapper=map) -> dict:
    found = list(mapper(case, range(cases), [seed] * cases))
    broken = Counter(rule for _, c in found for rule in c["broken"])
    return {
        "histories": cases,
        "kinds": len(KINDS),
        "with_a_broken_rule": sum(bool(c["broken"]) for _, c in found),
        "broken": dict(broken),
        "first_advice": dict(
            Counter(re.sub(r"-.*", "", c["brief"].recommendations[0].id) for _, c in found).most_common()
        ),
    }
