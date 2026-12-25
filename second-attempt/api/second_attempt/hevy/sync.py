"""Copies one user's Hevy data into our store. Network first, then one short write transaction."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from ..contracts import SyncResult, UnitSystem
from ..errors import HevyDisconnected, HevyRejected
from ..intelligence.lifts import classify
from ..storage import Repo, SessionMaker
from . import normalise
from .client import HevyClient
from .oauth import UserLocks

FIRST_SYNC_PAGES = 40               # 400 workouts: over two years at three sessions a week
EVENT_PAGES = 30                    # more changes than this since the last sync: read everything again
LIST_PAGES = 30
TEMPLATE_MAX_AGE = timedelta(days=1)
CLOCK_OVERLAP = timedelta(minutes=5)     # re-reads a few events rather than missing one to clock skew


class HevySync:
    def __init__(self, client: HevyClient, sessions: SessionMaker):
        self._client, self._sessions = client, sessions
        self._locks = UserLocks()

    async def units(self, user_id: str) -> UnitSystem | None:
        info = (await self._client.get(user_id, "user/info")).get("data") or {}
        return {"kg": UnitSystem.metric, "lbs": UnitSystem.imperial}.get(info.get("weight_unit"))

    async def run(self, user_id: str) -> SyncResult:
        async with self._locks(user_id):
            return await self._run(user_id)

    async def _run(self, user_id: str) -> SyncResult:
        started = datetime.now(UTC)
        async with self._sessions() as db:
            user = await Repo(db, user_id).user()
            if user is None:
                raise HevyDisconnected
        denied: list[str] = []

        async def optional(label: str, path: str) -> list[dict[str, Any]] | None:
            try:
                items, _ = await self._client.pages(user_id, path, LIST_PAGES)
                return items
            except HevyRejected as error:
                if error.upstream_status != 403:
                    raise
                denied.append(label)
                return None

        deleted: list[str] = []
        full = user.events_since is None
        if not full:
            since = user.events_since.isoformat().replace("+00:00", "Z")
            events, pages = await self._client.pages(user_id, "workouts/events", EVENT_PAGES, since=since)
            full = pages > EVENT_PAGES
            raw_workouts = [e["workout"] for e in events if e.get("type") == "updated" and e.get("workout")]
            deleted = [str(e["id"]) for e in events if e.get("type") == "deleted" and e.get("id")]
        partial = user.history_partial
        if full:
            raw_workouts, pages = await self._client.pages(user_id, "workouts", FIRST_SYNC_PAGES)
            partial = pages > FIRST_SYNC_PAGES
        workouts = [w for w in map(normalise.workout, raw_workouts) if w]

        raw_routines = await optional("routines", "routines")
        raw_weights = (await optional("body measurements", "body_measurements")
                       if user.body_measurements_consent else None)
        fresh = user.templates_synced_at and started - user.templates_synced_at < TEMPLATE_MAX_AGE
        if fresh:
            async with self._sessions() as db:
                known = {t.id for t in await Repo(db, user_id).templates()}
            fresh = all(e.template_id in known for w in workouts for e in w.exercises)
        raw_templates = None if fresh else await optional("exercises", "exercise_templates")

        try:
            async with self._sessions() as db:
                repo = Repo(db, user_id)
                user = await repo.user()
                if user is None:
                    raise HevyDisconnected
                await repo.save_workouts(workouts, replace_all=full)
                await repo.delete_workouts(deleted)
                if raw_routines is not None:
                    await repo.replace_routines([r for r in map(normalise.routine, raw_routines) if r])
                if raw_weights is not None and user.body_measurements_consent:
                    await repo.replace_body_weights([w for w in map(normalise.body_weight, raw_weights) if w])
                if raw_templates is not None:
                    templates = [t for t in map(normalise.template, raw_templates) if t]
                    await repo.replace_templates([t.model_copy(update={"lift": classify(t)}) for t in templates])
                    user.templates_synced_at = started
                user.events_since = started - CLOCK_OVERLAP
                user.last_sync_at = datetime.now(UTC)
                user.history_partial = partial
                result = SyncResult(
                    workouts=await repo.workout_count(), templates=len(await repo.templates()),
                    routines=len(await repo.routines()), body_weights=len(await repo.body_weights()),
                    finished_at=user.last_sync_at, partial=partial or bool(denied), message=_message(partial, denied))
                await db.commit()
        except IntegrityError as error:         # the user disconnected while we were reading from Hevy
            raise HevyDisconnected from error
        return result

    async def one_workout(self, user_id: str, workout_id: str) -> None:
        """Webhook path. Safe to repeat: the workout is replaced, never duplicated."""
        raw = await self._client.get(user_id, f"workouts/{workout_id}")
        workout = normalise.workout(raw.get("workout") or raw)
        if workout is None:
            return
        async with self._sessions() as db:
            repo = Repo(db, user_id)
            if await repo.user():
                await repo.save_workouts([workout])
                await db.commit()


def _message(partial: bool, denied: list[str]) -> str | None:
    parts = []
    if partial:
        parts.append(f"Your {FIRST_SYNC_PAGES * 10} most recent workouts were loaded. Older ones are not included.")
    if denied:
        parts.append(f"Hevy did not grant access to: {', '.join(denied)}.")
    return " ".join(parts) or None
