"""Fills a demo account. The data is synthetic; everything derived from it runs through the real modules."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

from .. import analysis
from ..contracts import AnalyseRequest, Experiment, ExperimentStatus, Lift, SetAnalysis, SetType, TrackedSet, Workout
from ..intelligence import experiments
from ..intelligence.history import similar_sets
from ..intelligence.progress import lift_progress
from ..storage import Repo
from .catalogue import TEMPLATES
from .lifter import BENCH_CHANGE_WEEK, WEEKS, body_weights, routines, workouts

CLIP = Path(__file__).with_name("tracked_demo.json")      # tracked from a rendered clip, not from a person


async def fill(repo: Repo, now: datetime) -> None:
    logged = workouts(now)
    await repo.save_workouts(logged)
    await repo.replace_templates(TEMPLATES)
    await repo.replace_routines(routines(now))
    await repo.replace_body_weights(body_weights(now))
    finished = await asyncio.to_thread(_finished_experiment, logged, now)
    if finished:
        await repo.save_experiment(finished)
    if CLIP.is_file():
        await repo.save_analysis(await asyncio.to_thread(_filmed_set, logged, now))


def _finished_experiment(logged: list[Workout], now: datetime) -> Experiment | None:
    """Replays a past test: designed from the log as it was then, observed and concluded from what followed."""
    then = now - timedelta(days=7 * (WEEKS - BENCH_CHANGE_WEEK) + 1)
    past = [w for w in logged if w.start_time <= then]
    draft = experiments.design(None, lift_progress(past, TEMPLATES, Lift.bench, then.date()), TEMPLATES, then,
                               "demo-experiment-bench")
    if draft is None:
        return None
    running = draft.model_copy(update={"status": ExperimentStatus.running, "started_on": then.date(), "is_demo": True})
    seen = experiments.observe(running, logged, [], TEMPLATES)
    return seen.model_copy(update={"status": ExperimentStatus.concluded, "result": experiments.conclude(seen)})


def _filmed_set(logged: list[Workout], now: datetime) -> SetAnalysis:
    """The rendered clip, linked to the latest missed set of the same lift if there is one."""
    tracked = TrackedSet.model_validate_json(CLIP.read_bytes())
    link, load, reps = {}, None, None
    by_id = {t.id: t for t in TEMPLATES}
    for workout in logged:
        for exercise in workout.exercises:
            for item in exercise.sets:
                if item.type is SetType.failure and by_id[exercise.template_id].lift is tracked.lift:
                    link = {"linked_workout_id": workout.id, "linked_exercise_index": exercise.index,
                            "linked_set_index": item.index}
                    load, reps = item.weight_kg, item.reps
    request = AnalyseRequest(tracked=tracked, load_kg=load, **link)
    result = analysis.analyse_set(request, id="demo-analysis", now=now,
                                  history=similar_sets(logged, TEMPLATES, tracked.lift, load, reps))
    return result.model_copy(update={"is_demo": True})
