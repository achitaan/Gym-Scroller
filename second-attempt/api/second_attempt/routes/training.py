from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query

from ..contracts import (
    CoachBrief,
    E1RMPoint,
    ExerciseTemplate,
    Lift,
    LiftProgress,
    MeetPlan,
    MeetRequest,
    Routine,
    SimilarSet,
    UnitSystem,
    Workout,
)
from ..errors import invalid, not_found
from ..hevy import normalise
from ..intelligence import history, meet
from ..intelligence.progress import exercise_points, lift_progress
from ..storage import Repo
from .deps import Ctx

router = APIRouter()
BODYWEIGHT_MAX_AGE = timedelta(days=60)     # older than this and it no longer describes the lifter on the platform


async def progress_by_lift(repo: Repo, now: datetime) -> dict[Lift, LiftProgress]:
    workouts, templates = await repo.workouts(), await repo.templates()
    return await asyncio.to_thread(
        lambda: {lift: lift_progress(workouts, templates, lift, now.date()) for lift in Lift})


@router.get("/workouts")
async def workouts(ctx: Ctx, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   before: datetime | None = None) -> list[Workout]:
    if before:
        try:
            before = (before if before.tzinfo else before.replace(tzinfo=UTC)).astimezone(UTC)
        except OverflowError as error:
            raise invalid("This date is out of range.") from error
    return await ctx.repo.workouts(limit, before)


@router.get("/templates")
async def templates(ctx: Ctx) -> list[ExerciseTemplate]:
    return await ctx.repo.templates()


@router.get("/exercise-history/{template_id}")
async def exercise_history(template_id: str, ctx: Ctx) -> list[E1RMPoint]:
    """The complete history of one exercise, which can reach further back than the synced workouts."""
    template = next((t for t in await ctx.repo.templates() if t.id == template_id), None)
    if template is None:
        raise not_found("This exercise")
    if ctx.user.is_demo:
        logged = await ctx.repo.workouts()
    else:
        body = await ctx.services.client.get(ctx.user.id, f"exercise_history/{template_id}")
        logged = normalise.history_workouts(body.get("exercise_history") or [], template.title)
    return exercise_points(logged, template_id)


@router.get("/routines")
async def routines(ctx: Ctx) -> list[Routine]:
    return await ctx.repo.routines()


@router.get("/progress")
async def progress(ctx: Ctx) -> list[LiftProgress]:
    return list((await progress_by_lift(ctx.repo, datetime.now(UTC))).values())


@router.get("/coach")
async def coach_brief(ctx: Ctx) -> CoachBrief:
    from ..intelligence import coach

    now, repo = datetime.now(UTC), ctx.repo
    by_lift = await progress_by_lift(repo, now)
    logged, known = await repo.workouts(), await repo.templates()
    analyses, experiments = await repo.analyses(), await repo.experiments()
    return await asyncio.to_thread(coach.brief, logged, known, by_lift, analyses, experiments, now,
                                   units=UnitSystem(ctx.user.units))


@router.get("/similar")
async def similar(ctx: Ctx, lift: Lift, load_kg: Annotated[float, Query(gt=0, le=1000)],
                  reps: Annotated[int | None, Query(ge=0, le=100)] = None) -> list[SimilarSet]:
    return history.similar_sets(await ctx.repo.workouts(), await ctx.repo.templates(), lift, load_kg, reps)


@router.post("/meet/plan")
async def meet_plan(request: MeetRequest, ctx: Ctx) -> MeetPlan:
    now = datetime.now(UTC)
    if request.bodyweight_kg is None:
        latest = next(iter(await ctx.repo.body_weights()), None)
        if latest and now.date() - latest.day <= BODYWEIGHT_MAX_AGE:
            request = request.model_copy(update={"bodyweight_kg": latest.weight_kg})
    by_lift = await progress_by_lift(ctx.repo, now)
    try:
        return await asyncio.to_thread(meet.plan, request, by_lift)
    except ValueError as error:
        raise invalid(str(error)) from error
