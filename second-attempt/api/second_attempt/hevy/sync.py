"""Copies one user's Hevy data into our store.

Workouts are read newest first and stored as they arrive, so a limit, an outage or a very long history leaves a usable
log behind and the next sync continues where this one stopped. What is stored is always an unbroken run of the most
recent workouts; its length says which page to continue from.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from ..contracts import SyncResult, UnitSystem, Workout
from ..errors import AppError, HevyDisconnected, HevyRateLimited, HevyRejected, HevyUnavailable
from ..intelligence.lifts import classify
from ..storage import Repo, SessionMaker
from ..storage.models import User
from . import normalise
from .client import PAGE_SIZE, HevyClient
from .oauth import UserLocks

HISTORY_PAGES = 80                  # per sync: 800 workouts, about five years at three sessions a week
EVENT_PAGES = 30                    # more changes than this since the last sync: read everything again
LIST_PAGES = 30
TEMPLATE_MAX_AGE = timedelta(days=1)
CLOCK_OVERLAP = timedelta(minutes=5)     # re-reads a few events rather than missing one to clock skew

log = logging.getLogger(__name__)


class HevySync:
    def __init__(self, client: HevyClient, sessions: SessionMaker):
        self._client, self._sessions = client, sessions
        self._locks = UserLocks()

    async def units(self, user_id: str) -> UnitSystem | None:
        info = (await self._client.get(user_id, "user/info")).get("data") or {}
        return {"kg": UnitSystem.metric, "lbs": UnitSystem.imperial}.get(info.get("weight_unit"))

    async def run(self, user_id: str) -> SyncResult:
        async with self._locks(user_id):
            try:
                return await self._run(user_id)
            except IntegrityError as error:         # the user disconnected while we were reading from Hevy
                raise HevyDisconnected from error

    async def _run(self, user_id: str) -> SyncResult:
        denied = await self._read_lists(user_id)
        started = datetime.now(UTC)
        async with self._sessions() as db:
            user = await self._user(db, user_id)
        restart = user.events_since is None or not await self._read_events(user_id, user.events_since, started)
        stopped = None
        if restart or user.history_partial:
            try:
                await self._read_history(user_id, started, restart)
            except (HevyRateLimited, HevyUnavailable) as error:
                async with self._sessions() as db:
                    if not await Repo(db, user_id).workout_count():
                        raise
                log.info("History read stopped early: %s", error.code)
                stopped = error
        async with self._sessions() as db:
            repo = Repo(db, user_id)
            user = await self._user(db, user_id)
            user.last_sync_at = datetime.now(UTC)
            result = SyncResult(
                workouts=await repo.workout_count(), templates=len(await repo.templates()),
                routines=len(await repo.routines()), body_weights=len(await repo.body_weights()),
                finished_at=user.last_sync_at, partial=user.history_partial or bool(denied), message=None)
            await db.commit()
        return result.model_copy(update={"message": _message(result.workouts, user.history_partial, stopped, denied)})

    @staticmethod
    async def _user(db: Any, user_id: str) -> User:
        user = await Repo(db, user_id).user()
        if user is None:
            raise HevyDisconnected
        return user

    async def _read_lists(self, user_id: str) -> list[str]:
        """Exercises, routines and body weight. Returns what Hevy did not grant access to."""
        started = datetime.now(UTC)
        async with self._sessions() as db:
            user = await self._user(db, user_id)
        denied: list[str] = []

        async def read(label: str, path: str) -> list[dict[str, Any]] | None:
            try:
                return (await self._client.pages(user_id, path, LIST_PAGES))[0]
            except HevyRejected as error:
                if error.upstream_status != 403:
                    raise
                denied.append(label)
                return None

        fresh = user.templates_synced_at and started - user.templates_synced_at < TEMPLATE_MAX_AGE
        templates = None if fresh else await read("exercises", "exercise_templates")
        routines = await read("routines", "routines")
        weights = await read("body measurements", "body_measurements") if user.body_measurements_consent else None
        async with self._sessions() as db:
            repo, user = Repo(db, user_id), await self._user(db, user_id)
            if templates is not None:
                known = [t for t in map(normalise.template, templates) if t]
                await repo.replace_templates([t.model_copy(update={"lift": classify(t)}) for t in known])
                user.templates_synced_at = started
            if routines is not None:
                await repo.replace_routines([r for r in map(normalise.routine, routines) if r])
            if weights is not None and user.body_measurements_consent:
                await repo.replace_body_weights([w for w in map(normalise.body_weight, weights) if w])
            await db.commit()
        return denied

    async def _read_events(self, user_id: str, since: datetime, started: datetime) -> bool:
        """Applies what changed since the last sync. False when that is so much that the history must be read again."""
        stamp = since.isoformat().replace("+00:00", "Z")
        events, pages = await self._client.pages(user_id, "workouts/events", EVENT_PAGES, since=stamp)
        if pages > EVENT_PAGES:
            return False
        raw = [e["workout"] for e in events if e.get("type") == "updated" and e.get("workout")]
        async with self._sessions() as db:
            repo, user = Repo(db, user_id), await self._user(db, user_id)
            await self._save(repo, user, [w for w in map(normalise.workout, raw) if w])
            await repo.delete_workouts([str(e["id"]) for e in events if e.get("type") == "deleted" and e.get("id")])
            user.events_since = started - CLOCK_OVERLAP
            await db.commit()
        await self._refresh_templates(user_id, raw)
        return True

    async def _read_history(self, user_id: str, started: datetime, restart: bool) -> None:
        size = PAGE_SIZE["workouts"]
        async with self._sessions() as db:
            stored = 0 if restart else await Repo(db, user_id).workout_count()
        first = max(1, stored // size)      # one page of overlap, because new workouts push older ones down
        async for batch in self._client.batches(user_id, "workouts", first, HISTORY_PAGES):
            async with self._sessions() as db:
                repo, user = Repo(db, user_id), await self._user(db, user_id)
                await repo.save_workouts([w for w in map(normalise.workout, batch.items) if w], replace_all=restart)
                if restart:
                    user.events_since, restart = started - CLOCK_OVERLAP, False
                user.history_partial = batch.last_page < batch.page_count
                await db.commit()

    async def _refresh_templates(self, user_id: str, raw: list[dict[str, Any]]) -> None:
        """A workout can use an exercise created after the daily read of the exercise list."""
        async with self._sessions() as db:
            known = {t.id for t in await Repo(db, user_id).templates()}
        used = {e.get("exercise_template_id") for w in raw for e in w.get("exercises") or []}
        for template_id in sorted(used - known - {None}):
            try:
                template = normalise.template(await self._client.get(user_id, f"exercise_templates/{template_id}"))
            except HevyRejected:        # deleted since, or not granted; the logged title still tells the lift
                continue
            if template:
                async with self._sessions() as db:
                    await Repo(db, user_id).save_template(template.model_copy(update={"lift": classify(template)}))
                    await db.commit()

    @staticmethod
    async def _save(repo: Repo, user: User, workouts: list[Workout]) -> None:
        """Skips workouts older than the stored run while the history is incomplete; the history read brings them."""
        if user.history_partial and (oldest := await repo.oldest_start()):
            workouts = [w for w in workouts if w.start_time >= oldest]
        await repo.save_workouts(sorted(workouts, key=lambda w: w.updated_at or w.start_time))   # the last one wins

    async def one_workout(self, user_id: str, workout_id: str) -> None:
        """Webhook path. Safe to repeat: the workout is replaced, never duplicated."""
        try:
            raw = await self._client.get(user_id, f"workouts/{workout_id}")
        except HevyRejected as error:
            if error.upstream_status == 404:        # deleted before we asked
                return
            raise
        workout = normalise.workout(raw)
        if workout is None:
            return
        async with self._sessions() as db:
            repo = Repo(db, user_id)
            if user := await repo.user():
                await self._save(repo, user, [workout])
                await db.commit()


def _message(count: int, partial: bool, stopped: AppError | None, denied: list[str]) -> str | None:
    parts = []
    if stopped:
        why = "Hevy is limiting requests" if isinstance(stopped, HevyRateLimited) else "Hevy stopped answering"
        parts.append(f"{why}, so only your {count} most recent workouts were read. "
                     "Sync again in a few minutes and it continues from there.")
    elif partial:
        parts.append(f"Your {count} most recent workouts were read. Sync again to add older ones.")
    if denied:
        parts.append(f"Hevy did not grant access to: {', '.join(denied)}.")
    return " ".join(parts) or None
