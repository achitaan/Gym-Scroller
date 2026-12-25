"""The call: a chance given by the lifter, the app and the lifter's own AI before a set. See intelligence.calls for the
rules. Nobody's number leaves this module before the reader has given their own.

The newest MAX_STORED calls of a lifter are kept. Making a call reads those of the last 21 days only, and there are at
most MAX_RECENT of them, so it costs the same however many are stored.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..ai.oauth import LOOPBACK
from ..contracts import Call, CallBoard, Caller, CallGuess, CallReplay, Contract, ExerciseTemplate, Lift, Workout
from ..errors import AppError, invalid, not_found
from ..intelligence import calls
from ..intelligence.calls import APP, YOU, CallRecord, Verdict
from ..storage.models import AiConnectionRow
from .deps import Context, Ctx

router = APIRouter()
MAX_OPEN = 10
MAX_RECENT = 60             # made within the days a call can stay open
MAX_STORED = 500
MAX_DROPS = 10              # of one call
MAX_AI_APPS = 5             # per call
MAX_REASON = 600


class NewCall(BaseModel):
    lift: Lift
    weight_kg: Annotated[float, Field(gt=0, le=600)]
    reps: Annotated[int, Field(ge=1, le=20)]


class OwnNumber(BaseModel):
    p_make: Annotated[float, Field(ge=0.01, le=0.99)]


@dataclass(frozen=True)
class _Log:
    workouts: list[Workout]
    templates: list[ExerciseTemplate]
    synced_at: datetime | None

    def sessions(self, lift: Lift) -> list[calls.Session]:
        return calls.lift_sessions(self.workouts, self.templates, lift)

    def verdicts(self, records: list[CallRecord], now: datetime) -> list[Verdict]:
        sessions = {lift: self.sessions(lift) for lift in {r.lift for r in records}}
        return [calls.settle(r, sessions[r.lift], now, self.synced_at) for r in records]


async def _log(ctx: Context, now: datetime, everything: bool = False) -> _Log:
    """Unless calls of any age are to be settled, only as much training as the app's own number looks at."""
    since = None if everything else now - timedelta(days=calls.MEMORY_DAYS + 1)
    synced_at = now if ctx.user.is_demo else ctx.user.last_sync_at      # nothing is ever synced into a demo log
    return _Log(await ctx.repo.workouts(since=since), await ctx.repo.templates(), synced_at)


async def _keep_closed(records: list[CallRecord], verdicts: list[Verdict], ctx: Context, now: datetime) -> None:
    """Remembers which calls a workout has settled, before anybody hears of it. Needs the user's write lock."""
    settled = [r.id for r, v in zip(records, verdicts, strict=True) if v.session and r.closed_at is None]
    for call_id in settled:
        if record := await ctx.repo.call(call_id):      # as it is now: a number may have come in since
            await ctx.repo.save_call(record.model_copy(update={"closed_at": now}))
    if settled:
        await ctx.db.commit()


async def board(ctx: Context) -> CallBoard:
    """Every call as the lifter may see it, settled from the log as it is now."""
    now = datetime.now(UTC)
    stored, log = await ctx.repo.calls(), await _log(ctx, now, everything=True)
    done_with = [r.id for r in stored if r.is_spent and now > r.open_until]
    records = [r for r in stored if r.id not in done_with]

    def work() -> tuple[CallBoard, list[Verdict]]:
        verdicts = log.verdicts(records, now)
        seen = calls.tell_apart([calls.view(r, v, now) for r, v in zip(records, verdicts, strict=True)])
        silent = calls.no_number(log.workouts, log.templates, now.date())
        return CallBoard(calls=seen, duels=calls.duels(seen), days_to_settle=calls.DAYS_TO_SETTLE,
                         recent_sets=calls.recent_top_sets(log.workouts, log.templates, now.date()),
                         no_number=silent, nothing_to_call=calls.NOTHING_TO_CALL if len(silent) == len(Lift) else None,
                         enough_calls=calls.ENOUGH_CALLS), verdicts
    found, verdicts = await asyncio.to_thread(work)
    if done_with or any(v.session and r.closed_at is None for r, v in zip(records, verdicts, strict=True)):
        async with ctx.services.write_locks(ctx.user.id):
            await _keep_closed(records, verdicts, ctx, now)
            if done_with:
                await ctx.repo.delete_calls(done_with)
                await ctx.db.commit()
    return found


@router.get("/calls")
async def read_board(ctx: Ctx) -> CallBoard:
    return await board(ctx)


@router.get("/calls/replay")
async def replay(ctx: Ctx) -> CallReplay:
    return await asyncio.to_thread(calls.replay, await ctx.repo.workouts(), await ctx.repo.templates())


@router.post("/calls")
async def create(request: NewCall, ctx: Ctx) -> Call:
    """The app gives its number here, before anybody else, and the answer says only that it has one.

    A set that was called and dropped within the 21 days is not called anew: the old call opens again as it was.
    """
    async with ctx.services.write_locks(ctx.user.id):
        now = datetime.now(UTC)
        window = now - timedelta(days=calls.DAYS_TO_SETTLE)
        log, records = await _log(ctx, now), await ctx.repo.calls(since=window)
        verdicts = await asyncio.to_thread(log.verdicts, records, now)
        await _keep_closed(records, verdicts, ctx, now)
        waiting = [r for r, v in zip(records, verdicts, strict=True) if v.status == "open"]
        if any(calls.is_near(r, request.lift, request.weight_kg, request.reps) for r in waiting):
            raise AppError(409, "same_call", "You already have an open call for this set, or for one less than a small "
                                             "plate step away. If your plan changed, drop that one first.")
        if len(waiting) >= MAX_OPEN:
            raise AppError(409, "too_many_calls", f"You have {len(waiting)} open calls. Drop one or lift first.")
        old = await asyncio.to_thread(lambda: calls.to_reopen(
            records, request.lift, request.weight_kg, request.reps, log.sessions(request.lift), now))
        if old:
            if len(old.pauses) >= MAX_DROPS:
                raise AppError(409, "dropped_often", f"You have dropped this set {MAX_DROPS + 1} times. You can call "
                                                     f"it again after {old.open_until:%d %b}.")
            return await _save(old.model_copy(update={
                "dropped_at": None, "pauses": [*old.pauses, (old.dropped_at, now)]}), log, ctx, now)
        if len(records) >= MAX_RECENT:
            raise AppError(409, "too_many_calls", f"You have made {len(records)} calls in {calls.DAYS_TO_SETTLE} days, "
                                                  "and that is the most this keeps track of. Call again in a few days.")
        said = await asyncio.to_thread(calls.forecast, log.workouts, log.templates, request.lift, request.weight_kg,
                                       request.reps, now.date())
        declined = isinstance(said, str)
        record = CallRecord(
            id=str(uuid.uuid4()), created_at=now, lift=request.lift, weight_kg=round(request.weight_kg, 3),
            reps=request.reps, app_declines=said if declined else None, is_demo=ctx.user.is_demo,
            guesses=[] if declined else [CallGuess(caller=APP, p_make=said.p_make, given_at=now,
                                                   estimate=said.estimate, needs_kg=said.needs_kg,
                                                   reason=said.caution)])
        await ctx.repo.trim_calls(MAX_STORED - 1, before=window)
        return await _save(record, log, ctx, now)


async def _save(record: CallRecord, log: _Log, ctx: Context, now: datetime) -> Call:
    await ctx.repo.save_call(record)
    await ctx.db.commit()
    return calls.tell_apart([calls.view(record, log.verdicts([record], now)[0], now)])[0]


async def _open(call_id: str, log: _Log, ctx: Context, now: datetime) -> CallRecord:
    """The call, if it is still open. A workout that answers it closes it, whether or not anybody looked yet."""
    record = await ctx.repo.call(call_id)
    if record is None:
        raise not_found("This call")
    [verdict] = log.verdicts([record], now)
    await _keep_closed([record], [verdict], ctx, now)
    if verdict.status != "open" or now > record.open_until:
        raise _closed()
    return record


def _closed() -> AppError:
    return AppError(409, "call_closed", "This call is closed. A number given now would not be a prediction.")


async def _give(call_id: str, caller: Caller, p_make: float, reason: str | None,
                ctx: Context) -> tuple[CallRecord, Call]:
    async with ctx.services.write_locks(ctx.user.id):
        now = datetime.now(UTC)
        log = await _log(ctx, now)
        record = await _open(call_id, log, ctx, now)
        if record.closed_at:
            raise _closed()
        if record.guess_of(caller):
            raise AppError(409, "already_called", "Your number is in. It cannot be changed.")
        others = [g.caller for g in record.guesses if g.caller.by == "ai"]
        # An unknown app gets a new id each time it registers, but not a new address. Programs on the lifter's own
        # computer all share one, so there it proves nothing.
        if caller.by == "ai" and any(o.address == caller.address for o in others) and caller.address not in LOOPBACK:
            raise AppError(409, "already_called", "An app from the same address has already called this set, and each "
                                                  "has one number.")
        if caller.by == "ai" and len(others) >= MAX_AI_APPS:
            raise AppError(409, "too_many_apps", "Enough AI apps have called this set.")
        guess = CallGuess(caller=caller, p_make=calls.chance(p_make), given_at=now, reason=reason)
        record = record.model_copy(update={"guesses": [*record.guesses, guess]})
        return record, await _save(record, log, ctx, now)


@router.post("/calls/{call_id}/number")
async def give_number(call_id: str, request: OwnNumber, ctx: Ctx) -> Call:
    return (await _give(call_id, YOU, request.p_make, None, ctx))[1]


@router.post("/calls/{call_id}/drop")
async def drop(call_id: str, ctx: Ctx) -> Call:
    async with ctx.services.write_locks(ctx.user.id):
        now = datetime.now(UTC)
        log = await _log(ctx, now)
        record = await _open(call_id, log, ctx, now)
        return await _save(record.model_copy(update={"dropped_at": now}), log, ctx, now)


# ---------- for the user's own AI, through its tools ----------
class AiCall(Contract):
    """All an AI app may know about an open call. Nobody else's number is in it, and nothing hints at one."""
    call_id: str
    lift: Lift
    weight_kg: float
    reps: int
    made_on: datetime
    open_until: datetime
    your_number: float | None             # what this app said before; it cannot be changed
    lifter_has_a_number: bool             # while False, telling the lifter your number would sway theirs


async def _app(ctx: Context, connection_id: str) -> Caller:
    """Which app this is. It keeps its identity when it connects or registers again under another name, as far as we can
    know: Claude and ChatGPT by their addresses, any other app by its registration."""
    row = await ctx.db.scalar(select(AiConnectionRow).where(
        AiConnectionRow.id == connection_id, AiConnectionRow.user_id == ctx.user.id))
    if row is None:
        raise AppError(401, "not_connected", "This connection has ended. The user can connect again.")
    return Caller(by="ai", id=f"client:{row.client_id}" if row.kind == "other" else row.kind, name=row.app_name,
                  address=row.returns_to)


def _for_ai(record: CallRecord, app: Caller) -> AiCall:
    own = record.guess_of(app)
    return AiCall(call_id=record.id, lift=record.lift, weight_kg=record.weight_kg, reps=record.reps,
                  made_on=record.created_at, open_until=record.open_until, your_number=own.p_make if own else None,
                  lifter_has_a_number=record.guess_of(YOU) is not None)


async def open_calls(ctx: Context, connection_id: str) -> list[AiCall]:
    """Calls that still take a number, newest first. Needs the training scope: the sets come from the lifter's plan."""
    app, now = await _app(ctx, connection_id), datetime.now(UTC)
    records = await ctx.repo.calls(since=now - timedelta(days=calls.DAYS_TO_SETTLE))
    log = await _log(ctx, now)
    verdicts = await asyncio.to_thread(log.verdicts, records, now)
    async with ctx.services.write_locks(ctx.user.id):
        await _keep_closed(records, verdicts, ctx, now)
    return [_for_ai(r, app) for r, v in zip(records, verdicts, strict=True) if calls.takes_numbers(r, v, now)]


async def place_ai_call(ctx: Context, call_id: str, p_make: float, reason: str, connection_id: str) -> AiCall:
    """Stores the AI's number, once per app and call. Raises AppError when the call is closed or already has one."""
    if not 0.01 <= p_make <= 0.99:
        raise invalid("Give a chance from 0.01 to 0.99, for example 0.8 for 8 in 10.")
    reason = " ".join(reason.split())
    if not reason or len(reason) > MAX_REASON:
        raise invalid(f"Give a reason of 1 to {MAX_REASON} characters.")
    app = await _app(ctx, connection_id)
    record, _ = await _give(call_id, app, p_make, reason, ctx)
    return _for_ai(record, app)
