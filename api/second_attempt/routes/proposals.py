"""The only code path that changes anything in Hevy, and only from an explicit apply call."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..contracts import Routine, RoutineChange, RoutineProposal
from ..errors import AppError, invalid, not_found
from ..hevy import normalise
from .deps import Context, Ctx
from .limits import MAX_CHANGES, ChangeIn, Label, Text, room_for_edit

router = APIRouter()


class ProposalRequest(BaseModel):
    routine_id: Label
    changes: Annotated[list[ChangeIn], Field(min_length=1, max_length=MAX_CHANGES)]
    reason: Text
    experiment_id: Label | None = None


async def _read_hevy(ctx: Context, routine_id: str) -> tuple[dict[str, Any], Routine]:
    body = await ctx.services.client.get(ctx.user.id, f"routines/{routine_id}")
    raw = body.get("routine") or body
    routine = normalise.routine(raw)
    if routine is None:
        raise AppError(502, "hevy_unavailable", "Hevy sent an answer we could not read.")
    return raw, routine


def _edit(routine: Routine, changes: list[RoutineChange]) -> Routine:
    try:
        return normalise.edit(routine, changes)
    except ValueError as error:
        raise invalid(str(error)) from error


async def _with_known_titles(ctx: Context, changes: list[RoutineChange]) -> list[RoutineChange]:
    titles = {t.id: t.title for t in await ctx.repo.templates()}
    out = []
    for change in changes:
        if change.kind == "add_exercise":
            if change.template_id not in titles:
                raise invalid("This exercise is not in your Hevy exercise list.")
            change = change.model_copy(update={"title": titles[change.template_id]})
        out.append(change)
    return out


@router.get("/proposals")
async def list_all(ctx: Ctx) -> list[RoutineProposal]:
    return await ctx.repo.proposals()


async def current_routine(routine_id: str, ctx: Context) -> Routine:
    """As it is in Hevy right now, not as it was at the last sync."""
    found = await ctx.repo.routine(routine_id)
    if found is None:
        raise not_found("This routine")
    if not ctx.user.is_demo:
        _, found = await _read_hevy(ctx, routine_id)
        await ctx.repo.save_routine(found)
    return found


async def propose(before: Routine, changes: list[RoutineChange], reason: str, ctx: Context,
                  experiment_id: str | None = None, suggested_by: str | None = None,
                  connection_id: str | None = None) -> RoutineProposal:
    """Stores the edit for the user to decide on. Nothing is written to Hevy. Needs the user's write lock."""
    changes = await _with_known_titles(ctx, changes)
    proposal = RoutineProposal(
        id=str(uuid.uuid4()), routine_id=before.id, routine_title=before.title, before=before,
        after=_edit(before, changes), changes=changes, reason=reason, status="pending", is_demo=ctx.user.is_demo,
        created_at=datetime.now(UTC), experiment_id=experiment_id, suggested_by=suggested_by,
        connection_id=connection_id)
    await room_for_edit(ctx.repo)
    await ctx.repo.save_proposal(proposal)
    await ctx.db.commit()
    return proposal


@router.post("/proposals")
async def create(request: ProposalRequest, ctx: Ctx) -> RoutineProposal:
    if request.experiment_id and await ctx.repo.experiment(request.experiment_id) is None:
        raise not_found("This experiment")
    before = await current_routine(request.routine_id, ctx)
    async with ctx.services.write_locks(ctx.user.id):
        return await propose(before, request.changes, request.reason, ctx, request.experiment_id)


async def _pending(proposal_id: str, ctx: Context) -> RoutineProposal:
    found = await ctx.repo.proposal(proposal_id)
    if found is None:
        raise not_found("This proposal")
    if found.status == "stale":
        raise _stale()
    if found.status != "pending":
        raise AppError(409, "wrong_status", f"This proposal was already {found.status}.")
    return found


def _stale() -> AppError:
    return AppError(409, "stale", "This routine changed in Hevy since the proposal was made. Nothing was written. "
                                  "Create a new proposal to see the current version.")


@router.post("/proposals/{proposal_id}/apply")
async def apply(proposal_id: str, ctx: Ctx) -> RoutineProposal:
    async with ctx.services.write_locks(ctx.user.id):
        proposal = await _pending(proposal_id, ctx)
        await ctx.db.commit()
        if ctx.user.is_demo:
            current = await ctx.repo.routine(proposal.routine_id)
        else:
            raw, current = await _read_hevy(ctx, proposal.routine_id)
        if current != proposal.before:
            # A retry after a lost answer: the routine already is what the user approved, so do not write twice.
            if current is None or not normalise.same_content(current, proposal.after):
                await ctx.repo.save_proposal(proposal.model_copy(update={"status": "stale"}))
                await ctx.db.commit()
                raise _stale()
        elif ctx.user.is_demo:
            current = proposal.after.model_copy(update={"updated_at": datetime.now(UTC)})
        else:
            after = _edit(current, proposal.changes)
            await ctx.services.client.put_routine(
                ctx.user.id, proposal.routine_id, normalise.routine_put_body(raw, after, proposal.changes))
            _, current = await _read_hevy(ctx, proposal.routine_id)
        applied = proposal.model_copy(update={"status": "applied", "after": current})
        await ctx.repo.save_routine(current)
        await ctx.repo.save_proposal(applied)
        await ctx.db.commit()
        return applied


@router.post("/proposals/{proposal_id}/reject")
async def reject(proposal_id: str, ctx: Ctx) -> RoutineProposal:
    async with ctx.services.write_locks(ctx.user.id):
        rejected = (await _pending(proposal_id, ctx)).model_copy(update={"status": "rejected"})
        await ctx.repo.save_proposal(rejected)
        await ctx.db.commit()
        return rejected
