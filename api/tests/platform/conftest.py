from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import func, select

from second_attempt.config import Settings
from second_attempt.main import create_app
from second_attempt.storage.models import USER_TABLES, User

from ..fake_hevy import CLIENT_ID, CLIENT_SECRET, FakeHevy


class Browser(httpx.AsyncClient):
    """A cookie jar that sends the CSRF header like the web app does."""

    async def connect(self, hevy: FakeHevy, user: str, measurements: int = 0) -> None:
        started = await self.get("/api/auth/hevy/start", params={"measurements": measurements})
        back = urlsplit(hevy.authorize(started.headers["location"], user))
        done = await self.get(f"{back.path}?{back.query}")
        assert done.headers["location"] == "/?connected=1"
        self.headers["X-CSRF-Token"] = (await self.get("/api/session")).json()["csrf_token"]

    async def demo(self) -> dict:
        response = await self.post("/api/auth/demo")
        assert response.status_code == 200, response.text
        self.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        return response.json()


class Harness:
    def __init__(self, app, hevy: FakeHevy):
        self.app, self.hevy = app, hevy
        self.browsers: list[Browser] = []

    @property
    def services(self):
        return self.app.state.services

    def browser(self) -> Browser:
        settings = self.services.settings       # a client keeps Secure cookies to itself on http
        browser = Browser(transport=httpx.ASGITransport(self.app, raise_app_exceptions=False),
                          base_url=settings.public_url if settings.secure_cookies else "http://test")
        self.browsers.append(browser)
        return browser

    async def row_counts(self) -> dict[str, int]:
        async with self.services.sessions() as db:
            return {t.__tablename__: await db.scalar(select(func.count()).select_from(t)) for t in [User, *USER_TABLES]}


class Held:
    """A request whose body stops in the middle until `finish`."""

    def __init__(self, http, path: str, body: bytes, headers: dict):
        self._go, self._body = asyncio.Event(), body
        self.answer = asyncio.create_task(http.post(path, content=self._parts(), headers=headers))

    async def _parts(self):
        yield self._body[:5]
        await self._go.wait()
        yield self._body[5:]

    async def finish(self) -> httpx.Response:
        self._go.set()
        return await asyncio.wait_for(self.answer, 10)


@asynccontextmanager
async def started(app):
    """In a task of its own, as under uvicorn: pytest ends a fixture in another task than it began, and the task group
    of the MCP session manager does not allow that."""
    ready, stop = asyncio.Event(), asyncio.Event()

    async def serve() -> None:
        async with app.router.lifespan_context(app):
            ready.set()
            await stop.wait()
    server, waiter = asyncio.create_task(serve()), asyncio.create_task(ready.wait())
    await asyncio.wait({server, waiter}, return_when=asyncio.FIRST_COMPLETED)
    waiter.cancel()
    if server.done():
        server.result()         # raises what stopped the start
    try:
        yield
    finally:
        stop.set()
        await server


@asynccontextmanager
async def running(settings: Settings):
    hevy = FakeHevy()
    app = create_app(settings, transport=hevy.transport)
    async with started(app):
        harness = Harness(app, hevy)
        yield harness
        for browser in harness.browsers:
            await browser.aclose()
    assert hevy.drift == []         # nothing we sent or were answered differs from openapi.json


def make_settings(tmp_path, **changes) -> Settings:
    return Settings(_env_file=None, **{
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/test.db", "hevy_client_id": CLIENT_ID,
        "hevy_client_secret": CLIENT_SECRET, "web_dist": str(tmp_path / "dist"), **changes})


@pytest.fixture
async def harness(tmp_path):
    async with running(make_settings(tmp_path)) as h:
        yield h
