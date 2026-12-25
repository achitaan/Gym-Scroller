from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import cache

import pytest
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from sqlalchemy import select

from second_attempt.ai import oauth, server
from second_attempt.contracts import SetAnalysis
from second_attempt.demo import seed
from second_attempt.storage import Repo
from second_attempt.storage.models import AiClientRow, AiConnectionRow, User

from ..fake_hevy import data
from ..platform.conftest import harness  # noqa: F401  (pytest finds fixtures by name)

SET = "set:demo-analysis"
FILM, ALL = ("film",), ("film", "training")


class Ai:
    """A real client session. Keeps every answer as it went over the wire."""

    def __init__(self, client: Client):
        self.client, self.wire = client, []

    async def _call(self, name: str, arguments: dict):
        result = await self.client.call_tool(name, arguments)
        self.wire.append(result.model_dump_json())
        return result

    async def read(self, name: str, **arguments) -> dict:
        result = await self._call(name, arguments)
        assert not result.is_error, result.content[0].text
        assert json.loads(result.content[0].text) == result.structured_content
        return result.structured_content

    async def refused(self, name: str, **arguments) -> str:
        result = await self._call(name, arguments)
        assert result.is_error, result.content[0].text
        return result.content[0].text

    async def note(self, body: str, *evidence: str, title: str = "What the bar did", **more) -> dict:
        return await self.read("leave_note", title=title, body=body, evidence=list(evidence), **more)

    async def no_note(self, body: str, *evidence: str, title: str = "What the bar did", **more) -> str:
        return await self.refused("leave_note", title=title, body=body, evidence=list(evidence), **more)


class Lifter:
    def __init__(self, harness, browser, user_id: str):  # noqa: F811
        self.harness, self.browser, self.id = harness, browser, user_id
        self.server = server.build(harness.services, oauth.Provider(harness.services))

    @asynccontextmanager
    async def ai(self, scopes=ALL, kind: str = "claude", app: str = "Claude", connection: str = "c1"):
        client = f"client-{connection}"
        token = AccessToken(token="t", client_id=client, scopes=list(scopes), subject=self.id,
                            claims={"connection_id": connection, "app_name": app, "kind": kind})
        async with self.harness.services.sessions() as db:
            if await db.get(User, self.id):
                await db.merge(AiClientRow(id=client, doc="", created_at=datetime.now(UTC)))
                await db.merge(AiConnectionRow(
                    id=connection, user_id=self.id, client_id=client, app_name=app, kind=kind, returns_to="claude.ai",
                    shares_training="training" in scopes, created_at=datetime.now(UTC)))
                await db.commit()
        before = auth_context_var.set(AuthenticatedUser(token))     # copied into the server's task by the client
        try:
            async with Client(self.server) as client:
                yield Ai(client)
        finally:
            auth_context_var.reset(before)

    @asynccontextmanager
    async def repo(self):
        async with self.harness.services.sessions() as db:
            yield Repo(db, self.id)
            await db.commit()

    async def set_units(self, units: str) -> None:
        async with self.harness.services.sessions() as db:
            (await db.get(User, self.id)).units = units
            await db.commit()


@cache
def _filmed_json() -> str:
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as pool:         # a loop of its own: tests already run in one
        return pool.submit(lambda: asyncio.run(seed.prepare(datetime.now(UTC)))).result().filmed.model_dump_json()


def filmed(**changes) -> SetAnalysis:
    """A squat set of four reps where the last one is missed."""
    return SetAnalysis.model_validate_json(_filmed_json()).model_copy(update=changes)


async def _user_id(harness, hevy_id: str | None) -> str:  # noqa: F811
    async with harness.services.sessions() as db:
        return (await db.scalars(select(User.id).where(User.hevy_user_id == hevy_id))).one()


@pytest.fixture
async def demo(harness):  # noqa: F811
    browser = harness.browser()
    await browser.demo()
    return Lifter(harness, browser, await _user_id(harness, None))


@pytest.fixture
async def lifter(harness):  # noqa: F811
    """A Hevy user with a log, one routine and one filmed set that is linked to the log."""
    harness.hevy.workouts["u1"] = data.history(60, datetime.now(UTC))
    harness.hevy.routines["u1"] = [data.routine()]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    await browser.post("/api/sync")
    found = Lifter(harness, browser, await _user_id(harness, "u1"))
    async with found.repo() as repo:
        await repo.save_analysis(filmed(id="mine", is_demo=False, linked_workout_id="w0000", linked_exercise_index=0,
                                        linked_set_index=1, load_kg=183.7051))
    harness.hevy.requests.clear()
    return found
