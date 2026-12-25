"""The only code path that changes anything in Hevy, and only from an explicit apply call."""
from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..contracts import AppliedEdit, Experiment, Routine, RoutineChange, RoutineProposal
from ..errors import AppError, invalid, not_found
from ..hevy import normalise
from .deps import Context, Ctx
from .experiments import added_exercises, still_has
from .limits import MAX_CHANGES, ChangeIn, Label, Text, room_for_edit

router = APIRouter()
TWICE = "This routine already has an exercise that this edit adds, so it would be there twice."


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


def already_in(routine: Routine, changes: list[RoutineChange], test: Experiment | None) -> bool:
    """Whether the user applied an edit for this test before that added the same exercise, and it is still there."""
    earlier = [a for a in test.applied_to if a.routine_id == routine.id] if test else []
    return any(added_exercises(changes) & still_has(routine, a) for a in earlier)


def _already_there(routine: Routine) -> AppError:
    return AppError(409, "already_there", f"This change is already in {routine.title}.")


def _adds_again(before: Routine, changes: list[RoutineChange]) -> bool:
    there = {e.template_id for e in before.exercises}
    added = [c.template_id for c in changes if c.kind == "add_exercise"]
    return bool(there & set(added)) or len(set(added)) < len(added)


async def propose(before: Routine, changes: list[RoutineChange], reason: str, ctx: Context,
                  test: Experiment | None = None, suggested_by: str | None = None,
                  connection_id: str | None = None, cautions: list[str] | None = None) -> RoutineProposal:
    """Stores the edit for the user to decide on. Nothing is written to Hevy. Needs the user's write lock.

    `cautions` are ours. Neither a browser nor an AI app can send any."""
    if already_in(before, changes, test):
        raise _already_there(before)
    changes, cautions = await _with_known_titles(ctx, changes), [*(cautions or [])]
    if _adds_again(before, changes):        # by accident or on purpose: only the user can tell
        cautions.append(TWICE)
    proposal = RoutineProposal(
        id=str(uuid.uuid4()), routine_id=before.id, routine_title=before.title, before=before,
        after=_edit(before, changes), changes=changes, reason=reason, status="pending", is_demo=ctx.user.is_demo,
        created_at=datetime.now(UTC), experiment_id=test.id if test else None, suggested_by=suggested_by,
        connection_id=connection_id, cautions=cautions)
    await room_for_edit(ctx.repo)
    await ctx.repo.save_proposal(proposal)
    await ctx.db.commit()
    return proposal


@router.post("/proposals")
async def create(request: ProposalRequest, ctx: Ctx) -> RoutineProposal:
    before = await current_routine(request.routine_id, ctx)
    async with ctx.services.write_locks(ctx.user.id):
        test = await ctx.repo.experiment(request.experiment_id) if request.experiment_id else None
        if request.experiment_id and test is None:
            raise not_found("This experiment")
        return await propose(before, request.changes, request.reason, ctx, test,
                             cautions=test.cautions if test else None)


async def _test_of(proposal: RoutineProposal, ctx: Context) -> Experiment | None:
    return await ctx.repo.experiment(proposal.experiment_id) if proposal.experiment_id else None


async def _pending(proposal_id: str, ctx: Context) -> RoutineProposal:
    found = await ctx.repo.proposal(proposal_id)
    if found is None:
        raise not_found("This proposal")
    if found.status == "stale":
        routine = await ctx.repo.routine(found.routine_id)
        raise _already_there(routine) if routine and already_in(
            routine, found.changes, await _test_of(found, ctx)) else _stale()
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
        # A retry after a lost answer: the routine already is what the user approved, so do not write twice.
        written = current and current != proposal.before and normalise.same_content(current, proposal.after)
        there = current and already_in(current, proposal.changes, await _test_of(proposal, ctx))
        if not written and (there or current != proposal.before):
            await ctx.repo.save_proposal(proposal.model_copy(update={"status": "stale"}))
            await ctx.db.commit()
            raise _already_there(current) if there else _stale()
        if ctx.user.is_demo:
            current = proposal.after.model_copy(update={"updated_at": datetime.now(UTC)})
        elif not written:
            after = _edit(current, proposal.changes)
            await ctx.services.client.put_routine(
                ctx.user.id, proposal.routine_id, normalise.routine_put_body(raw, after, proposal.changes))
            _, current = await _read_hevy(ctx, proposal.routine_id)
        applied = proposal.model_copy(update={"status": "applied", "after": current})
        await ctx.repo.save_routine(current)
        await ctx.repo.save_proposal(applied)
        await _remember(applied, ctx)
        await ctx.db.commit()
        return applied


async def _remember(applied: RoutineProposal, ctx: Context) -> None:
    """On the test, so that its change is not added again. Other open edits that would do so have lost their point."""
    test = await _test_of(applied, ctx)
    if test is None or not (added := added_exercises(applied.changes)):
        return
    count = Counter(e.template_id for e in applied.after.exercises)
    places = {a.routine_id: a for a in test.applied_to}
    earlier = places[applied.routine_id].exercises if applied.routine_id in places else {}
    places[applied.routine_id] = AppliedEdit(
        routine_id=applied.routine_id, routine_title=applied.after.title,
        exercises={**earlier, **{template_id: count[template_id] for template_id in added}})
    await ctx.repo.save_experiment(test.model_copy(update={"applied_to": list(places.values())}))
    for other in await ctx.repo.proposals():
        if (other.status, other.experiment_id, other.routine_id) == ("pending", test.id, applied.routine_id) and (
                added_exercises(other.changes) & added):
            await ctx.repo.save_proposal(other.model_copy(update={"status": "stale"}))


@router.post("/proposals/{proposal_id}/reject")
async def reject(proposal_id: str, ctx: Ctx) -> RoutineProposal:
    async with ctx.services.write_locks(ctx.user.id):
        rejected = (await _pending(proposal_id, ctx)).model_copy(update={"status": "rejected"})
        await ctx.repo.save_proposal(rejected)
        await ctx.db.commit()
        return rejected
