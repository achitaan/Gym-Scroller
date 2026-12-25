"""One tool call: who is asking, for whom, and what they may see."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from mcp.server.auth.middleware.auth_context import get_access_token
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from .. import demo
from ..contracts import (
    CoachNote,
    Experiment,
    FailurePattern,
    Lift,
    LiftProgress,
    RoutineProposal,
    SetAnalysis,
    UnitSystem,
)
from ..errors import AppError, NotSignedIn
from ..intelligence.progress import lift_progress
from ..routes.deps import Context, Services
from ..routes.experiments import refresh
from ..storage import Repo
from ..storage.models import AiConnectionRow, User
from .facts import camera_only
from .oauth import TRAINING, may_get_training, training_blocked


@dataclass(frozen=True)
class Call:
    ctx: Context
    app_name: str
    kind: str
    connection_id: str
    training: bool              # may see what comes from Hevy

    @property
    def repo(self) -> Repo:
        return self.ctx.repo

    @property
    def pounds(self) -> bool:
        return self.training and self.ctx.user.units == UnitSystem.imperial

    @property
    def unit(self) -> bool | None:
        """For views.shown. None shows weights in both units: the user's choice is part of their Hevy account."""
        return self.pounds if self.training else None

    @property
    def app_page(self) -> str:
        return self.ctx.services.settings.public_url.rstrip("/")

    @property
    def coach_page(self) -> str:
        return f"{self.app_page}/coach"

    async def stored_set(self, set_id: str) -> SetAnalysis:
        """With everything in it. Only what `visible` returns may go out."""
        wanted = set_id.strip().removeprefix("set:").partition("/")[0]
        if wanted == demo.EXAMPLE_ID:
            return await demo.example()
        found = await self.repo.analysis(wanted)
        if found is None:
            raise AppError(404, "not_found", "There is no filmed set with this id. Call list_filmed_sets for the ids.")
        return found

    async def filmed_set(self, set_id: str) -> SetAnalysis:
        return self.visible(await self.stored_set(set_id))

    def hidden_load(self, stored: SetAnalysis) -> str | None:
        """That there is a load may be said. Which one may not."""
        if self.training or stored.load_kg is None or not stored.linked_workout_id:
            return None
        return "In the training log, which is not shared with you."

    def own(self, item: CoachNote | Experiment | RoutineProposal) -> bool:
        """By the connection it came through. Any app can call itself "Claude"."""
        return bool(item.connection_id) and item.connection_id == self.connection_id

    def own_film_test(self, e: Experiment) -> bool:
        """A test this app may read about without the log: it named it itself, and the camera alone measures it."""
        return (self.own(e) and e.metric != "e1rm" and not e.changes
                and e.pattern is not FailurePattern.load_jump)

    def need_room(self, items: Sequence[CoachNote | Experiment | RoutineProposal], each: int, total: int, what: str,
                  then: str = "decide on them") -> None:
        """Counted per connection, so that one app cannot take the places of the others. The total only guards the
        page and the database. Its refusal names no number: how much other apps left is not this one's business."""
        if (mine := sum(map(self.own, items))) >= each:
            why = f"{mine} {what} by you are already there, which is the most one app can have"
        elif len(items) >= total:
            why = f"There is no room for more {what}"
        else:
            return
        raise AppError(409, "too_many", f"Nothing was saved. {why}. The user can {then} on the Coach page: "
                                        f"{self.coach_page}")

    async def progress(self, lift: Lift) -> LiftProgress:
        workouts, templates = await self.repo.workouts(), await self.repo.templates()
        return await asyncio.to_thread(lift_progress, workouts, templates, lift, datetime.now(UTC).date())

    async def experiment(self, test_id: str) -> Experiment:
        found = await self.repo.experiment(test_id.strip().removeprefix("test:").partition("/")[0])
        if found is None:
            raise AppError(404, "not_found", "There is no test with this id. Call list_tests for the ids.")
        found = (await refresh(self.repo, [found]))[0]
        await self.ctx.db.commit()
        return found

    def visible(self, filmed: SetAnalysis) -> SetAnalysis:
        """Every filmed set passes here before any of it goes out."""
        return filmed if self.training else camera_only(filmed)

    def why_no_training(self) -> str | None:
        """For the AI to pass on to the user. None when training data is shared."""
        if self.training:
            return None
        blocked = training_blocked(self.ctx.services.settings, self.ctx.user, self.kind)
        if blocked:
            return (f"Not possible with this app yet. {blocked} For the training log itself, the user can connect "
                    "Hevy's own connector to this app.")
        return ("The user connected this app without sharing training from Hevy. To change that, they disconnect it on "
                f"the Coach page ({self.coach_page}), connect it again and tick \"Also share my training from Hevy\".")

    def need_training(self, what: str) -> None:
        if reason := self.why_no_training():
            raise AppError(403, "training_not_shared", f"{what} not shared with you. {reason} Tell the user, and go on "
                                                       "with what the filmed sets show.")


@asynccontextmanager
async def open_call(services: Services) -> AsyncIterator[Call]:
    """The token was checked when the headers came in. The user may have disconnected the app since."""
    token = get_access_token()
    if token is None or not token.subject:
        raise NotSignedIn
    ended = AppError(401, "not_connected", "This connection has ended. The user can connect again.")
    this_one = (AiConnectionRow.id == (token.claims or {}).get("connection_id"),
                AiConnectionRow.user_id == token.subject)
    async with services.sessions() as db:
        found = (await db.execute(
            select(User, AiConnectionRow).join(AiConnectionRow, AiConnectionRow.user_id == User.id).where(*this_one)
        )).first()
        await db.commit()       # returns the connection to the pool while the tool talks to Hevy or computes
        if found is None:
            raise ended
        user, connection = found

        @event.listens_for(db.sync_session, "before_commit")
        def still_connected(session: Session) -> None:
            """Whatever a tool stores after waiting for Hevy. The lock makes a disconnect wait until it is stored."""
            if session.scalar(select(AiConnectionRow.id).where(*this_one)
                              .with_for_update(read=True, key_share=True)) is None:
                raise ended

        yield Call(Context(user, "", db, Repo(db, user.id), services), connection.app_name, connection.kind,
                   connection.id, TRAINING in token.scopes and connection.shares_training
                   and may_get_training(services.settings, user, connection.kind))
