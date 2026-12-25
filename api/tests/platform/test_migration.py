"""The migration must build the same schema as the models. Set SA_TEST_POSTGRES_URL to check PostgreSQL as well."""
import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from second_attempt.hevy import HevyOAuth, RateLimiter
from second_attempt.storage import make_engine, make_sessions
from second_attempt.storage.models import User

from ..fake_hevy import data
from .ai_app import App, query
from .conftest import make_settings, running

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


def test_an_app_that_called_itself_claude_loses_the_bare_name(tmp_path):
    url, file = f"sqlite+aiosqlite:///{tmp_path}/m.db", f"{tmp_path}/m.db"
    alembic(url, "upgrade", "0003")
    with sqlite3.connect(file) as db:
        for table, row in (("users", {"id": "u"}), ("ai_clients", {"id": "x"}), ("ai_clients", {"id": "y"})):
            needed = [c[1] for c in db.execute(f"PRAGMA table_info({table})") if c[3] and c[4] is None]
            values = {column: "0" for column in needed} | row
            places = ", ".join("?" * len(values))
            db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({places})", [*values.values()])
        db.execute("INSERT INTO ai_connections (id, user_id, client_id, app_name, kind, returns_to, shares_training, "
                   "created_at) VALUES ('a', 'u', 'x', 'Claude', 'other', 'evil.example', 0, '2026-12-01'), "
                   "('b', 'u', 'y', 'Claude', 'claude', 'claude.ai', 1, '2026-12-01')")
    db.close()
    alembic(url, "upgrade", "head")
    with sqlite3.connect(file) as db:
        names = db.execute("SELECT app_name FROM ai_connections ORDER BY id").fetchall()
    db.close()
    assert names == [("Claude (evil.example)",), ("Claude",)]


@pytest.fixture
def postgres():
    alembic(POSTGRES, "upgrade", "head")
    alembic(POSTGRES, "check")
    yield POSTGRES
    alembic(POSTGRES, "downgrade", "base")


@pytest.mark.skipif(not POSTGRES, reason="SA_TEST_POSTGRES_URL is not set")
async def test_full_flow_on_migrated_postgres(tmp_path, postgres):
    async with running(make_settings(tmp_path, database_url=postgres)) as harness:
        harness.hevy.workouts["u1"], harness.hevy.routines["u1"] = [data.simple_workout("w1")], [data.routine()]
        browser, demo = harness.browser(), harness.browser()
        await browser.connect(harness.hevy, "u1", measurements=1)
        harness.hevy.expire_access_tokens()    # forces the refresh path with SELECT FOR UPDATE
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


@pytest.mark.skipif(not POSTGRES, reason="SA_TEST_POSTGRES_URL is not set")
async def test_ai_tokens_are_spent_once_on_postgres(tmp_path, postgres):
    """Only a real server runs these at the same time, and only there can they lock each other out."""
    async with running(make_settings(tmp_path, database_url=postgres)) as harness:
        browser = harness.browser()
        await browser.connect(harness.hevy, "u1")
        app = App(harness)
        code = await app.allowed(browser)
        spent = await asyncio.gather(*(app.redeem(code) for _ in range(6)))
        assert sorted(r.status_code for r in spent) == [200] + [400] * 5
        await app.connect(browser)
        answers = await asyncio.gather(*(app.refresh() for _ in range(6)), browser.post("/api/auth/disconnect"))
        assert {r.status_code for r in answers} <= {200, 204, 400}
        assert set((await harness.row_counts()).values()) == {0}


@pytest.mark.skipif(not POSTGRES, reason="SA_TEST_POSTGRES_URL is not set")
async def test_an_app_connected_twice_at_once_has_one_connection_on_postgres(tmp_path, postgres):
    async with running(make_settings(tmp_path, database_url=postgres)) as harness:
        browsers = [harness.browser() for _ in range(4)]
        first = App(harness)
        await first.register()
        for browser in browsers:
            await browser.connect(harness.hevy, "u1")
        for _ in range(10):
            asked = []
            for browser in browsers:
                app = App(harness)
                app.info = first.info
                asked.append((browser, app, await app.ask(browser)))
            answers = await asyncio.gather(*(
                b.post(f"/api/ai/requests/{request}/approve", json={}) for b, _, request in asked))
            assert [a.status_code for a in answers] == [200] * 4
            assert (await harness.row_counts())["ai_connections"] == 1
            redeemed = [await app.redeem(query(a.json()["redirect_to"])["code"])
                        for a, (_, app, _) in zip(answers, asked, strict=True)]
            assert sorted(r.status_code for r in redeemed) == [200, 400, 400, 400]      # the later one won
        await browsers[0].post("/api/auth/disconnect")
