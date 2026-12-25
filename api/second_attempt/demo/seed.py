"""Fills a demo account. The data is synthetic; everything derived from it runs through the real modules."""
from __future__ import annotations

import asyncio
import random
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from .. import analysis
from ..contracts import (
    AnalyseRequest,
    CallGuess,
    Experiment,
    ExperimentStatus,
    Lift,
    SetAnalysis,
    SetType,
    TrackedSet,
    Workout,
)
from ..intelligence import calls, experiments
from ..intelligence.history import similar_sets
from ..intelligence.progress import lift_progress
from ..storage import Repo
from .catalogue import TEMPLATES
from .lifter import BENCH_CHANGE_WEEK, SEED, WEEKS, body_weights, routines, workouts

CLIP = Path(__file__).with_name("tracked_demo.json")      # tracked from a rendered clip, not from a person
CALLED = {Lift.squat: range(21, 27), Lift.bench: [24], Lift.deadlift: [24]}     # weeks whose top set was called
WAITING_KG = 170.0                                                              # a squat single close to an even chance
EXAMPLE_ID, EXAMPLE_KG = "example", 160.0
OWN_NUMBERS = [0.7, 0.75, 0.8, 0.85, 0.9, 0.95]                                 # what the synthetic lifter draws from


@dataclass(frozen=True)
class Demo:
    hour: datetime
    logged: list[Workout]
    finished: Experiment | None
    filmed: SetAnalysis | None
    called: list[calls.CallRecord]


_one_at_a_time = threading.Lock()


@lru_cache(maxsize=2)
def _build(hour: datetime) -> Demo:
    logged = workouts(hour)
    return Demo(hour, logged, _finished_experiment(logged, hour), _filmed_set(logged, hour) if CLIP.is_file() else None,
                [*_calls(logged), _open_call(logged, hour)])


def _shared(hour: datetime) -> Demo:
    with _one_at_a_time:
        return _build(hour)


async def prepare(now: datetime) -> Demo:
    """About a second of computing, shared by everyone who starts the demo within the hour. Needs no database."""
    return await asyncio.to_thread(_shared, now.replace(minute=0, second=0, microsecond=0))


async def fill(repo: Repo, demo: Demo) -> None:
    await repo.save_workouts(demo.logged)
    await repo.replace_templates(TEMPLATES)
    await repo.replace_routines(routines(demo.hour))
    await repo.replace_body_weights(body_weights(demo.hour))
    if demo.finished:
        await repo.save_experiment(demo.finished)
    if demo.filmed:
        await repo.save_analysis(demo.filmed)
    for call in demo.called:
        await repo.save_call(call)


@lru_cache(maxsize=1)
def _example() -> SetAnalysis:
    tracked = TrackedSet.model_validate_json(CLIP.read_bytes())
    result = analysis.analyse_set(AnalyseRequest(tracked=tracked, load_kg=EXAMPLE_KG), id=EXAMPLE_ID,
                                  now=datetime.now(UTC))
    return result.model_copy(update={"is_demo": True})


async def example() -> SetAnalysis:
    """The rendered clip for people who have not filmed anything. It is read, never stored: no account holds it, so
    nothing that is worked out for a user can rest on it."""
    return await asyncio.to_thread(_example)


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


def _calls(logged: list[Workout]) -> list[calls.CallRecord]:
    """Past top sets, each called the evening before. The app's number comes from the log as it was then, the lifter's
    own is drawn at random, and the outcome is left to the code that settles real calls."""
    rng, out = random.Random(SEED), []
    for lift, weeks in CALLED.items():
        for session in calls.lift_sessions(logged, TEMPLATES, lift):
            week = int(session.workout_id.split("-")[2])
            if week not in weeks:
                continue
            weight, reps, _ = calls.asked_of(session)
            eve = session.start - timedelta(hours=20)
            said = calls.forecast([w for w in logged if w.start_time < eve], TEMPLATES, lift, weight, reps, eve.date())
            out.append(calls.CallRecord(
                id=f"demo-call-{week}-{lift.value}", created_at=eve, lift=lift, weight_kg=weight, reps=reps,
                is_demo=True, guesses=[CallGuess(caller=calls.YOU, p_make=rng.choice(OWN_NUMBERS), given_at=eve),
                                       _by_app(said, eve)]))
    return out


def _open_call(logged: list[Workout], now: datetime) -> calls.CallRecord:
    """A single that waits for a number by whoever opens the demo. Nothing is logged after it, so it stays open."""
    said = calls.forecast(logged, TEMPLATES, Lift.squat, WAITING_KG, 1, now.date())
    return calls.CallRecord(id="demo-call-open", created_at=now, lift=Lift.squat, weight_kg=WAITING_KG, reps=1,
                            is_demo=True, guesses=[_by_app(said, now)])


def _by_app(said: calls.Forecast, at: datetime) -> CallGuess:
    return CallGuess(caller=calls.APP, p_make=said.p_make, given_at=at, estimate=said.estimate, needs_kg=said.needs_kg,
                     reason=said.caution)


def _filmed_set(logged: list[Workout], now: datetime) -> SetAnalysis:
    """The rendered clip as the latest missed set of the same lift, if there is one: filmed on the day of that workout,
    with the log as it was before it."""
    tracked = TrackedSet.model_validate_json(CLIP.read_bytes())
    link, load, reps, before, filmed = {}, None, None, logged, now
    by_id = {t.id: t for t in TEMPLATES}
    for workout in logged:
        for exercise in workout.exercises:
            for item in exercise.sets:
                if item.type is SetType.failure and by_id[exercise.template_id].lift is tracked.lift:
                    link = {"linked_workout_id": workout.id, "linked_exercise_index": exercise.index,
                            "linked_set_index": item.index}
                    load, reps = item.weight_kg, item.reps
                    before = [w for w in logged if w.start_time < workout.start_time]
                    filmed = min(now, workout.end_time or workout.start_time)
    request = AnalyseRequest(tracked=tracked, load_kg=load, **link)
    result = analysis.analyse_set(request, id="demo-analysis", now=filmed,
                                  history=similar_sets(before, TEMPLATES, tracked.lift, load, reps))
    return result.model_copy(update={"is_demo": True})
