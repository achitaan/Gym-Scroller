"""The migration must build the same schema as the models. Set SA_TEST_POSTGRES_URL to check PostgreSQL as well."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from second_attempt.hevy import HevyOAuth, RateLimiter
from second_attempt.storage import make_engine, make_sessions
from second_attempt.storage.models import User

from .conftest import make_settings, running
from .fake_hevy import raw_routine, raw_workout

API = Path(__file__).parents[2]
POSTGRES = os.environ.get("SA_TEST_POSTGRES_URL")


def alembic(url: str, *command: str) -> None:
    done = subprocess.run([sys.executable, "-m", "alembic", "-x", f"url={url}", *command],
                          capture_output=True, text=True, cwd=API)
    assert done.returncode == 0, done.stderr


def test_migration_matches_models_on_sqlite(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path}/m.db"
    for command in (["upgrade", "head"], ["check"], ["downgrade", "base"]):
        alembic(url, *command)


@pytest.fixture
def postgres():
    alembic(POSTGRES, "upgrade", "head")
    alembic(POSTGRES, "check")
    yield POSTGRES
    alembic(POSTGRES, "downgrade", "base")


@pytest.mark.skipif(not POSTGRES, reason="SA_TEST_POSTGRES_URL is not set")
async def test_full_flow_on_migrated_postgres(tmp_path, postgres):
    async with running(make_settings(tmp_path, database_url=postgres)) as harness:
        harness.hevy.workouts["u1"], harness.hevy.routines["u1"] = [raw_workout("w1")], [raw_routine()]
        browser, demo = harness.browser(), harness.browser()
        await browser.connect(harness.hevy, "u1", measurements=1)
        harness.hevy.access.clear()         # forces the refresh path with SELECT FOR UPDATE
        for _ in range(2):
            assert (await browser.post("/api/sync")).json()["workouts"] == 1
        await demo.demo()
        assert len((await demo.get("/api/progress")).json()) == 3
        proposal = (await browser.post("/api/proposals", json={"routine_id": "r1", "reason": "x", "changes": [
            {"kind": "remove_set", "exercise_index": 0, "set_index": 2, "rationale": "x"}]})).json()
        assert (await browser.post(f"/api/proposals/{proposal['id']}/apply")).json()["status"] == "applied"
        await demo.post("/api/auth/disconnect")
        await browser.post("/api/auth/disconnect")
        assert set((await harness.row_counts()).values()) == {0}


@pytest.mark.skipif(not POSTGRES, reason="SA_TEST_POSTGRES_URL is not set")
async def test_two_server_processes_do_not_spend_a_refresh_token_twice(tmp_path, postgres):
    """Separate engines and separate in-process locks, as in two workers: only the row lock can serialise them."""
    settings = make_settings(tmp_path, database_url=postgres)
    async with running(settings) as harness:
        browser = harness.browser()
        await browser.connect(harness.hevy, "u1")
        async with harness.services.sessions() as db:
            owner = await db.scalar(select(User.id))
        engines = [make_engine(settings.database_url) for _ in range(2)]
        async with httpx.AsyncClient(transport=harness.hevy.transport) as http:
            workers = [HevyOAuth(http, settings, make_sessions(engine), RateLimiter()) for engine in engines]
            tokens = await asyncio.gather(*(w.access_token(owner, rejected="access-1") for w in workers * 5))
        for engine in engines:
            await engine.dispose()
        assert set(tokens) == {"access-2"} and harness.hevy.issued == 2
        await browser.post("/api/auth/disconnect")
