from __future__ import annotations

import asyncio
import os
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile

from .. import analysis, demo
from ..contracts import AnalyseRequest, Experiment, Lift, RepOutcome, SetAnalysis, UnitSystem
from ..errors import AppError, invalid, not_found
from ..intelligence import experiments
from ..intelligence.history import similar_sets
from ..storage import Repo
from .deps import Context, Ctx
from .limits import check_film, room_for_film
from .training import progress_by_lift

router = APIRouter()
# Bar speed depends on load, so an earlier set is only a fair reference close to the same weight.
REFERENCE_LOAD_BAND = 0.05
REFERENCE_CANDIDATES = 20
UPLOAD_CHUNK = 1 << 20
UPLOAD_PREFIX = "sa-upload-"
ABANDONED_AFTER_S = 3600


def delete_abandoned_uploads() -> None:
    """A killed process cannot delete its video. Runs at start; the age spares uploads of a process that is still up."""
    for left in Path(tempfile.gettempdir()).glob(f"{UPLOAD_PREFIX}*"):
        if left.stat().st_mtime < time.time() - ABANDONED_AFTER_S:
            left.unlink(missing_ok=True)


def pick_reference(earlier: list[SetAnalysis], load_kg: float | None) -> SetAnalysis | None:
    """The fastest comparable set this lifter has filmed, if there is one."""
    def comparable(a: SetAnalysis) -> bool:
        return (load_kg is not None and a.load_kg is not None and not a.is_demo
                and abs(a.load_kg / load_kg - 1) <= REFERENCE_LOAD_BAND
                and a.metrics.best_mean_velocity.value is not None
                and any(r.outcome is RepOutcome.completed for r in a.reps))
    return max(filter(comparable, earlier), key=lambda a: a.metrics.best_mean_velocity.value, default=None)


async def _linked_set(request: AnalyseRequest, repo: Repo) -> tuple[AnalyseRequest, int | None]:
    """Checks the link to a logged set and reads load and reps from it."""
    if request.linked_workout_id is None:
        return request, None
    workout = await repo.workout(request.linked_workout_id)
    if workout is None:
        raise not_found("The linked workout")
    exercise, position = request.linked_exercise_index, request.linked_set_index
    if exercise is None or position is None:
        return request, None
    if not 0 <= exercise < len(workout.exercises) or not 0 <= position < len(workout.exercises[exercise].sets):
        raise invalid("The linked set does not exist in that workout.")
    logged = workout.exercises[exercise].sets[position]
    if request.load_kg is None:
        request = request.model_copy(update={"load_kg": logged.weight_kg})
    return request, logged.reps


async def analyse_and_store(request: AnalyseRequest, ctx: Context) -> SetAnalysis:
    repo, lift = ctx.repo, request.tracked.lift
    if request.load_kg is not None and not 0 < request.load_kg <= 1000:
        raise invalid("Enter a load between 0 and 1000 kg.")
    check_film(request.tracked)
    await room_for_film(repo, ctx.user.is_demo)
    request, reps = await _linked_set(request, repo)
    similar = similar_sets(await repo.workouts(), await repo.templates(), lift, request.load_kg, reps)
    reference = pick_reference(await repo.analyses(lift, REFERENCE_CANDIDATES), request.load_kg)
    try:
        result = await asyncio.to_thread(analysis.analyse_set, request, id=str(uuid.uuid4()), now=datetime.now(UTC),
                                         reference=reference, history=similar)
    except ValueError as error:
        raise invalid(str(error)) from error
    await repo.save_analysis(result)
    await ctx.db.commit()
    return result


@router.post("/analyses")
async def create(request: AnalyseRequest, ctx: Ctx) -> SetAnalysis:
    return await analyse_and_store(request, ctx)


@router.get("/analyses")
async def list_all(ctx: Ctx) -> list[SetAnalysis]:
    return await ctx.repo.analyses()


@router.post("/analyses/upload")
async def upload(ctx: Ctx, file: Annotated[UploadFile, File()], lift: Annotated[Lift, Form()],
                 load_kg: Annotated[float | None, Form()] = None,
                 consent: Annotated[bool, Form()] = False) -> SetAnalysis:
    """Opt-in server tracking. The video exists on disk only while this request runs."""
    if not consent:
        raise invalid("Your video is only uploaded if you agree to it.")
    model_dir = ctx.services.settings.model_dir
    try:        # OpenCV and ONNX Runtime are an optional install
        from ..vision import models_available, track_video
    except ImportError as error:
        raise _no_vision() from error
    if not models_available(model_dir):
        raise _no_vision()
    await room_for_film(ctx.repo, ctx.user.is_demo)
    limit = ctx.services.settings.max_upload_mb * 1_000_000
    handle, name = tempfile.mkstemp(prefix=UPLOAD_PREFIX, suffix=".mp4")
    try:
        size = 0
        with os.fdopen(handle, "wb") as target:
            while chunk := await file.read(UPLOAD_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise AppError(413, "too_large", f"Videos can be up to {ctx.services.settings.max_upload_mb} MB.")
                await asyncio.to_thread(target.write, chunk)
        async with ctx.services.vision_slot:
            tracked = await asyncio.to_thread(track_video, name, lift, model_dir=model_dir)
    except ValueError as error:
        raise invalid(str(error)) from error
    finally:
        await asyncio.to_thread(Path(name).unlink, True)
        await file.close()
    return await analyse_and_store(AnalyseRequest(tracked=tracked, load_kg=load_kg), ctx)


def _no_vision() -> AppError:
    return AppError(501, "vision_unavailable",
                    "This server cannot track videos. Film in the app instead, it tracks on your phone.")


@router.get("/analyses/{analysis_id}")
async def get_one(analysis_id: str, ctx: Ctx) -> SetAnalysis:
    if analysis_id == demo.EXAMPLE_ID:
        return await demo.example()
    found = await ctx.repo.analysis(analysis_id)
    if found is None:
        raise not_found("This analysis")
    return found


@router.delete("/analyses/{analysis_id}", status_code=204)
async def delete_one(analysis_id: str, ctx: Ctx) -> None:
    if not await ctx.repo.delete_analysis(analysis_id):
        raise not_found("This analysis")
    await ctx.db.commit()


@router.post("/analyses/{analysis_id}/experiment")
async def design_experiment(analysis_id: str, ctx: Ctx) -> Experiment:
    """A draft. Nothing is stored until the user accepts it with POST /experiments."""
    if analysis_id == demo.EXAMPLE_ID:
        raise AppError(422, "example", "This set belongs to a synthetic lifter. Film one of yours to test a change.")
    source, now = await get_one(analysis_id, ctx), datetime.now(UTC)
    progress = (await progress_by_lift(ctx.repo, now))[source.lift]
    draft = experiments.design(source, progress, await ctx.repo.templates(), now, str(uuid.uuid4()),
                               units=UnitSystem(ctx.user.units))
    if draft is None:
        raise AppError(422, "inconclusive", "There is no fair test to build from this set yet. That takes one clear "
                                            "cause and something to compare with: a logged history of the lift, or a "
                                            "measured video with the load filled in.")
    return draft
