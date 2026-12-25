from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter

from ..contracts import AppliedEdit, Experiment, ExperimentStatus, Routine, RoutineChange
from ..errors import AppError, not_found
from ..intelligence import experiments
from ..storage import Repo
from .deps import Context, Ctx
from .limits import ExperimentIn, room_for_test

router = APIRouter()
ACTIVE = {ExperimentStatus.running, ExperimentStatus.ready_to_read}


async def refresh(repo: Repo, items: list[Experiment]) -> list[Experiment]:
    """Re-reads the training log and the filmed sets for every experiment that is still collecting data."""
    if not any(e.status in ACTIVE for e in items):
        return items
    workouts, analyses, templates = await repo.workouts(), await repo.analyses(limit=None), await repo.templates()
    out = []
    for item in items:
        if item.status in ACTIVE:
            seen = await asyncio.to_thread(experiments.observe, item, workouts, analyses, templates)
            # Not over what the user did to it in the meantime. The next look counts its sessions again.
            if seen != item and await repo.experiment(item.id) == item:
                await repo.save_experiment(seen)
            item = seen
        out.append(item)
    return out


def added_exercises(changes: list[RoutineChange]) -> set[str]:
    return {c.template_id for c in changes if c.kind == "add_exercise" and c.template_id}


def still_has(routine: Routine, edit: AppliedEdit) -> set[str]:
    """What the edit added and the user has not taken out again. Counted, because a routine can hold an exercise twice:
    a test may add lighter squats to a squat day."""
    now = Counter(e.template_id for e in routine.exercises)
    return {template_id for template_id, count in edit.exercises.items() if now[template_id] >= count}


async def for_user(repo: Repo, items: list[Experiment]) -> list[Experiment]:
    """With only those routines in `applied_to` that have the change of the test now, as of the last sync."""
    if not any(e.applied_to for e in items):
        return items
    routines = {r.id: r for r in await repo.routines()}
    return [e.model_copy(update={"applied_to": [
        a.model_copy(update={"routine_title": r.title}) for a in e.applied_to
        if (r := routines.get(a.routine_id)) and (kept := still_has(r, a)) and added_exercises(e.changes) <= kept]})
        for e in items]


async def _get(experiment_id: str, ctx: Context, allowed: set[ExperimentStatus]) -> Experiment:
    found = await ctx.repo.experiment(experiment_id)
    if found is None:
        raise not_found("This experiment")
    if found.status not in allowed:
        raise AppError(409, "wrong_status", f"This experiment is already {found.status.value.replace('_', ' ')}.")
    return found


async def _save(experiment: Experiment, ctx: Context) -> Experiment:
    await ctx.repo.save_experiment(experiment)
    await ctx.db.commit()
    return (await for_user(ctx.repo, [experiment]))[0]


@router.get("/experiments")
async def list_all(ctx: Ctx) -> list[Experiment]:
    found = await refresh(ctx.repo, await ctx.repo.experiments())
    await ctx.db.commit()
    return await for_user(ctx.repo, found)


@router.post("/experiments")
async def create(draft: ExperimentIn, ctx: Ctx) -> Experiment:
    async with ctx.services.write_locks(ctx.user.id):
        return await store_draft(draft, ctx)


async def store_draft(draft: Experiment, ctx: Context, suggested_by: str | None = None,
                      connection_id: str | None = None) -> Experiment:
    """Only baseline sessions we can trace to the user's own data are kept; observe() then re-reads their values.

    Nobody but an AI app's own tool names an app, its connection, its reason or a caution about its loads, so what a
    browser sends is dropped.
    Needs the user's write lock, or two at once could both take the last place.
    """
    await room_for_test(ctx.repo)
    if draft.source_analysis_id and await ctx.repo.analysis(draft.source_analysis_id) is None:
        raise not_found("The analysis behind this experiment")
    known = {f"workout:{w.id}" for w in await ctx.repo.workouts()}
    known |= {f"analysis:{a.id}" for a in await ctx.repo.analyses(limit=None)}
    baseline = [o for o in draft.observations if o.arm == "baseline" and o.source_ref in known]
    return await _save(draft.model_copy(update={
        "id": str(uuid.uuid4()), "created_at": datetime.now(UTC), "status": ExperimentStatus.proposed,
        "started_on": None, "observations": baseline, "result": None, "is_demo": ctx.user.is_demo,
        "suggested_by": suggested_by, "connection_id": connection_id,
        "suggested_reason": draft.suggested_reason if suggested_by else None,
        "cautions": draft.cautions if suggested_by else [], "applied_to": []}), ctx)


@router.post("/experiments/{experiment_id}/start")
async def start(experiment_id: str, ctx: Ctx) -> Experiment:
    async with ctx.services.write_locks(ctx.user.id):       # Apply writes to a test as well
        found = await _get(experiment_id, ctx, {ExperimentStatus.proposed})
        found = found.model_copy(update={"status": ExperimentStatus.running, "started_on": datetime.now(UTC).date()})
        return await _save((await refresh(ctx.repo, [found]))[0], ctx)


@router.post("/experiments/{experiment_id}/abandon")
async def abandon(experiment_id: str, ctx: Ctx) -> Experiment:
    async with ctx.services.write_locks(ctx.user.id):
        found = await _get(experiment_id, ctx, {ExperimentStatus.proposed, *ACTIVE})
        return await _save(found.model_copy(update={"status": ExperimentStatus.abandoned}), ctx)


@router.post("/experiments/{experiment_id}/conclude")
async def conclude(experiment_id: str, ctx: Ctx) -> Experiment:
    async with ctx.services.write_locks(ctx.user.id):
        found = (await refresh(ctx.repo, [await _get(experiment_id, ctx, ACTIVE)]))[0]
        result = await asyncio.to_thread(experiments.conclude, found)
        return await _save(found.model_copy(update={"status": ExperimentStatus.concluded, "result": result}), ctx)
