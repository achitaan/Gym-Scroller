"""All reads and writes of user data. A Repo is bound to one user; nothing here can span users."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..contracts import (
    AiConnection,
    BodyWeight,
    CoachNote,
    ExerciseTemplate,
    Experiment,
    Lift,
    Routine,
    RoutineProposal,
    SetAnalysis,
    Workout,
)
from ..intelligence.calls import CallRecord
from .models import (
    AiClientRow,
    AiConnectionRow,
    AiRequestRow,
    AiTokenRow,
    AnalysisRow,
    Base,
    BodyWeightRow,
    BrowserSession,
    CallRow,
    CoachNoteRow,
    ExperimentRow,
    ProposalRow,
    RoutineRow,
    TemplateRow,
    User,
    WorkoutRow,
)

UNUSED_CLIENT_LIFETIME = timedelta(days=7)
MAX_UNUSED_CLIENTS, MAX_PER_NETWORK = 10_000, 2_000         # some 40 MB
_UNUSED_CLIENT = ~select(AiConnectionRow).where(AiConnectionRow.client_id == AiClientRow.id).exists()
BATCH = 500     # keeps multi-row inserts below SQLite's and asyncpg's bound-parameter limits


class Repo:
    def __init__(self, db: AsyncSession, user_id: str):
        self.db, self.user_id = db, user_id

    async def user(self) -> User | None:
        return await self.db.get(User, self.user_id, populate_existing=True)

    # ---------- workouts ----------
    async def workouts(self, limit: int | None = None, before: datetime | None = None,
                       since: datetime | None = None) -> list[Workout]:
        query = (select(WorkoutRow.doc).where(WorkoutRow.user_id == self.user_id)
                 .order_by(WorkoutRow.start_time.desc(), WorkoutRow.id))
        if before:
            query = query.where(WorkoutRow.start_time < before)
        if since:
            query = query.where(WorkoutRow.start_time >= since)
        if limit:
            query = query.limit(limit)
        return [Workout.model_validate(doc) for doc in await self.db.scalars(query)]

    async def workout(self, workout_id: str) -> Workout | None:
        row = await self._row(WorkoutRow, workout_id)
        return Workout.model_validate(row.doc) if row else None

    async def workout_count(self) -> int:
        return await self._count(WorkoutRow)

    async def oldest_start(self) -> datetime | None:
        return await self.db.scalar(select(func.min(WorkoutRow.start_time)).where(WorkoutRow.user_id == self.user_id))

    async def save_workouts(self, workouts: Iterable[Workout], replace_all: bool = False) -> None:
        if replace_all:
            await self._clear(WorkoutRow)
        await self._upsert(WorkoutRow, [
            {"id": w.id, "start_time": w.start_time, "doc": w.model_dump(mode="json")} for w in workouts])

    async def delete_workouts(self, ids: Iterable[str]) -> None:
        for workout_id in ids:
            await self._delete(WorkoutRow, workout_id)

    # ---------- templates, routines, body weight ----------
    async def templates(self) -> list[ExerciseTemplate]:
        docs = await self.db.scalars(select(TemplateRow.doc).where(TemplateRow.user_id == self.user_id))
        return sorted((ExerciseTemplate.model_validate(d) for d in docs), key=lambda t: (t.title.lower(), t.id))

    async def replace_templates(self, templates: Iterable[ExerciseTemplate]) -> None:
        await self._clear(TemplateRow)
        await self._upsert(TemplateRow, [{"id": t.id, "doc": t.model_dump(mode="json")} for t in templates])

    async def save_template(self, template: ExerciseTemplate) -> None:
        await self._upsert(TemplateRow, [{"id": template.id, "doc": template.model_dump(mode="json")}])

    async def routines(self) -> list[Routine]:
        docs = await self.db.scalars(select(RoutineRow.doc).where(RoutineRow.user_id == self.user_id)
                                     .order_by(RoutineRow.position, RoutineRow.id))
        return [Routine.model_validate(doc) for doc in docs]

    async def routine(self, routine_id: str) -> Routine | None:
        row = await self._row(RoutineRow, routine_id)
        return Routine.model_validate(row.doc) if row else None

    async def replace_routines(self, routines: Iterable[Routine]) -> None:
        await self._clear(RoutineRow)
        await self._upsert(RoutineRow, [
            {"id": r.id, "position": i, "doc": r.model_dump(mode="json")} for i, r in enumerate(routines)])

    async def save_routine(self, routine: Routine) -> None:
        row = await self._row(RoutineRow, routine.id)
        await self._upsert(RoutineRow, [{"id": routine.id, "position": row.position if row else 0,
                                         "doc": routine.model_dump(mode="json")}])

    async def body_weights(self) -> list[BodyWeight]:
        rows = await self.db.scalars(select(BodyWeightRow).where(BodyWeightRow.user_id == self.user_id)
                                     .order_by(BodyWeightRow.day.desc()))
        return [BodyWeight(day=row.day, weight_kg=row.weight_kg) for row in rows]

    async def replace_body_weights(self, weights: Iterable[BodyWeight]) -> None:
        await self._clear(BodyWeightRow)
        await self._upsert(BodyWeightRow, [{"day": w.day, "weight_kg": w.weight_kg} for w in weights], keys=("day",))

    # ---------- analyses ----------
    async def analyses(self, lift: Lift | None = None, limit: int | None = 50) -> list[SetAnalysis]:
        query = (select(AnalysisRow.doc).where(AnalysisRow.user_id == self.user_id)
                 .order_by(AnalysisRow.created_at.desc(), AnalysisRow.id).limit(limit))
        if lift:
            query = query.where(AnalysisRow.lift == lift.value)
        return [SetAnalysis.model_validate(doc) for doc in await self.db.scalars(query)]

    async def analysis(self, analysis_id: str) -> SetAnalysis | None:
        row = await self._row(AnalysisRow, analysis_id)
        return SetAnalysis.model_validate(row.doc) if row else None

    async def save_analysis(self, analysis: SetAnalysis) -> None:
        await self._upsert(AnalysisRow, [{"id": analysis.id, "created_at": analysis.created_at,
                                          "lift": analysis.lift.value, "doc": analysis.model_dump(mode="json")}])

    async def analysis_count(self) -> int:
        return await self._count(AnalysisRow)

    async def delete_analysis(self, analysis_id: str) -> bool:
        return await self._delete(AnalysisRow, analysis_id)

    # ---------- experiments, proposals ----------
    async def experiments(self) -> list[Experiment]:
        return [Experiment.model_validate(doc) for doc in await self._newest(ExperimentRow)]

    async def experiment(self, experiment_id: str) -> Experiment | None:
        row = await self._row(ExperimentRow, experiment_id)
        return Experiment.model_validate(row.doc) if row else None

    async def save_experiment(self, experiment: Experiment) -> None:
        await self._save_dated(ExperimentRow, experiment)

    async def experiment_count(self) -> int:
        return await self._count(ExperimentRow)

    async def delete_experiments(self, ids: Iterable[str]) -> None:
        await self._delete_all(ExperimentRow, ids)

    async def proposals(self) -> list[RoutineProposal]:
        return [RoutineProposal.model_validate(doc) for doc in await self._newest(ProposalRow)]

    async def proposal(self, proposal_id: str) -> RoutineProposal | None:
        row = await self._row(ProposalRow, proposal_id)
        return RoutineProposal.model_validate(row.doc) if row else None

    async def save_proposal(self, proposal: RoutineProposal) -> None:
        await self._save_dated(ProposalRow, proposal)

    async def proposal_count(self) -> int:
        return await self._count(ProposalRow)

    async def delete_proposals(self, ids: Iterable[str]) -> None:
        await self._delete_all(ProposalRow, ids)

    # ---------- notes by the user's AI app ----------
    async def notes(self) -> list[CoachNote]:
        return [CoachNote.model_validate(doc) for doc in await self._newest(CoachNoteRow)]

    async def save_note(self, note: CoachNote) -> None:
        await self._save_dated(CoachNoteRow, note)

    async def delete_note(self, note_id: str) -> bool:
        return await self._delete(CoachNoteRow, note_id)

    async def connections(self) -> list[AiConnection]:
        rows = await self.db.scalars(select(AiConnectionRow).where(AiConnectionRow.user_id == self.user_id)
                                     .order_by(AiConnectionRow.created_at.desc(), AiConnectionRow.id))
        return [AiConnection.model_validate(row, from_attributes=True) for row in rows]

    # ---------- calls ----------
    async def calls(self, since: datetime | None = None) -> list[CallRecord]:
        return [CallRecord.model_validate(doc) for doc in await self._newest(CallRow, since)]

    async def call(self, call_id: str) -> CallRecord | None:
        """Locks the row until the commit: the lifter and an AI app may give their numbers at the same moment."""
        row = await self._row(CallRow, call_id, lock=True)
        return CallRecord.model_validate(row.doc) if row else None

    async def save_call(self, call: CallRecord) -> None:
        await self._save_dated(CallRow, call)

    async def delete_calls(self, ids: Iterable[str]) -> None:
        await self._delete_all(CallRow, ids)

    async def trim_calls(self, keep: int, before: datetime) -> None:
        """Deletes the oldest calls beyond the newest ``keep``, but none made since ``before``."""
        kept = (select(CallRow.id).where(CallRow.user_id == self.user_id)
                .order_by(CallRow.created_at.desc(), CallRow.id).limit(keep))
        await self.db.execute(delete(CallRow).where(
            CallRow.user_id == self.user_id, CallRow.created_at < before, CallRow.id.not_in(kept)))

    # ---------- helpers ----------
    async def _row(self, table: type[Base], row_id: str, lock: bool = False) -> Any | None:
        if "\0" in row_id:       # nothing has such an id, and PostgreSQL would answer with an error
            return None
        return await self.db.get(table, (self.user_id, row_id), populate_existing=True, with_for_update=lock or None)

    async def _newest(self, table: Any, since: datetime | None = None) -> Sequence[dict[str, Any]]:
        query = select(table.doc).where(table.user_id == self.user_id).order_by(table.created_at.desc(), table.id)
        return (await self.db.scalars(query.where(table.created_at >= since) if since else query)).all()

    async def _count(self, table: Any) -> int:
        return await self.db.scalar(select(func.count()).select_from(table).where(table.user_id == self.user_id)) or 0

    async def _save_dated(self, table: type[Base], item: Experiment | RoutineProposal | CoachNote | CallRecord) -> None:
        await self._upsert(table, [{"id": item.id, "created_at": item.created_at, "doc": item.model_dump(mode="json")}])

    async def _clear(self, table: Any) -> None:
        await self.db.execute(delete(table).where(table.user_id == self.user_id))

    async def _delete_all(self, table: Any, ids: Iterable[str]) -> None:
        await self.db.execute(delete(table).where(table.user_id == self.user_id, table.id.in_(list(ids))))

    async def _delete(self, table: Any, row_id: str) -> bool:
        if "\0" in row_id:
            return False
        result = await self.db.execute(delete(table).where(table.user_id == self.user_id, table.id == row_id))
        return result.rowcount > 0

    async def _upsert(self, table: type[Base], rows: list[dict[str, Any]], keys: tuple[str, ...] = ("id",)) -> None:
        unique = {tuple(row[k] for k in keys): {"user_id": self.user_id, **row} for row in rows}
        rows = list(unique.values())        # a page shift in Hevy can return the same item twice
        insert = pg_insert if self.db.get_bind().dialect.name == "postgresql" else sqlite_insert
        for start in range(0, len(rows), BATCH):
            statement = insert(table).values(rows[start:start + BATCH])
            updates = {c: statement.excluded[c] for c in rows[0] if c not in {"user_id", *keys}}
            await self.db.execute(statement.on_conflict_do_update(index_elements=["user_id", *keys], set_=updates))


async def purge_user(db: AsyncSession, user_id: str) -> None:
    """Deletes the user and, through ON DELETE CASCADE, every row that belongs to them."""
    await db.execute(delete(User).where(User.id == user_id))


async def purge_expired(db: AsyncSession, now: datetime) -> None:
    await db.execute(delete(User).where(User.is_demo.is_(True), User.expires_at < now))
    for table in (BrowserSession, AiRequestRow, AiTokenRow):
        await db.execute(delete(table).where(table.expires_at < now))
    # An AI app that let its last token expire has to ask again, so nothing is connected any more.
    await db.execute(delete(AiConnectionRow).where(
        ~select(AiTokenRow).where(AiTokenRow.connection_id == AiConnectionRow.id).exists()))
    await db.execute(delete(AiClientRow).where(
        AiClientRow.created_at < now - UNUSED_CLIENT_LIFETIME, _UNUSED_CLIENT,
        ~select(AiRequestRow).where(AiRequestRow.client_id == AiClientRow.id).exists()))


async def room_for_client(db: AsyncSession, network: str, now: datetime) -> bool:
    """Anyone may register an app, from as many addresses as they have. So the oldest make room: those of the same
    network when it holds its share, else those of the network with the most, which is whoever floods us.
    An app that is connected, or that somebody is deciding on right now, always stays."""
    idle = [_UNUSED_CLIENT, ~select(AiRequestRow).where(
        AiRequestRow.client_id == AiClientRow.id, AiRequestRow.expires_at > now).exists()]

    async def forget(network: str, count: int) -> int:
        # Locked ones are being connected or deleted right now, and waiting for them could end in a deadlock.
        oldest = list(await db.scalars(
            select(AiClientRow.id).where(AiClientRow.network == network, *idle).order_by(AiClientRow.created_at)
            .limit(count).with_for_update(skip_locked=True)))
        # Asked again now that they are locked: a request may have been opened in between.
        done = await db.execute(delete(AiClientRow).where(AiClientRow.id.in_(oldest), *idle)
                                .execution_options(synchronize_session=False))
        return done.rowcount

    held = await db.scalar(select(func.count()).select_from(AiClientRow).where(
        AiClientRow.network == network, _UNUSED_CLIENT)) or 0
    if (over := held - MAX_PER_NETWORK + 1) > 0 and await forget(network, over) < over:
        return False
    with_this = func.count() + case((AiClientRow.network == network, 1), else_=0)
    most = (await db.execute(select(AiClientRow.network, func.count()).where(*idle).group_by(AiClientRow.network)
                             .order_by(with_this.desc(), func.min(AiClientRow.created_at)))).all()
    if (over := sum(count for _, count in most) - MAX_UNUSED_CLIENTS + 1) > 0:
        await forget(most[0][0], over)
    return True
