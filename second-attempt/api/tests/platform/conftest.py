from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import func, select

from second_attempt.config import Settings
from second_attempt.main import create_app
from second_attempt.storage.models import USER_TABLES, User

from .fake_hevy import CLIENT_ID, CLIENT_SECRET, FakeHevy


class Browser(httpx.AsyncClient):
    """A cookie jar that sends the CSRF header like the web app does."""

    async def connect(self, hevy: FakeHevy, user: str, measurements: int = 0) -> None:
        started = await self.get("/api/auth/hevy/start", params={"measurements": measurements})
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        hevy.codes[f"code-{user}"] = user
        done = await self.get("/api/auth/hevy/callback", params={"code": f"code-{user}", "state": state})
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
        browser = Browser(transport=httpx.ASGITransport(self.app, raise_app_exceptions=False), base_url="http://test")
        self.browsers.append(browser)
        return browser

    async def row_counts(self) -> dict[str, int]:
        async with self.services.sessions() as db:
            return {t.__tablename__: await db.scalar(select(func.count()).select_from(t)) for t in [User, *USER_TABLES]}


@asynccontextmanager
async def running(settings: Settings):
    hevy = FakeHevy()
    app = create_app(settings, transport=hevy.transport)
    async with app.router.lifespan_context(app):
        harness = Harness(app, hevy)
        yield harness
        for browser in harness.browsers:
            await browser.aclose()


def make_settings(tmp_path, **changes) -> Settings:
    return Settings(_env_file=None, **{
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/test.db", "hevy_client_id": CLIENT_ID,
        "hevy_client_secret": CLIENT_SECRET, "web_dist": str(tmp_path / "dist"), **changes})


@pytest.fixture
async def harness(tmp_path):
    async with running(make_settings(tmp_path)) as h:
        yield h
