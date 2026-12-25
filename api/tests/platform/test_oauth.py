import asyncio
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, update

from second_attempt.errors import AppError, HevyDisconnected
from second_attempt.storage.models import OAuthToken, User

from ..fake_hevy import data
from .conftest import make_settings, running


async def user_id(harness) -> str:
    async with harness.services.sessions() as db:
        return await db.scalar(select(User.id))


async def expire(harness) -> None:
    async with harness.services.sessions() as db:
        await db.execute(update(OAuthToken).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()


async def test_connect(harness):
    harness.hevy.weight_unit["u1"] = "lbs"
    browser = harness.browser()
    started = await browser.get("/api/auth/hevy/start?measurements=1")
    target = urlsplit(started.headers["location"])
    query = parse_qs(target.query)
    assert started.status_code == 302 and target.netloc == "hevy.com" and target.path == "/oauth/authorize"
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["http://localhost:8000/api/auth/hevy/callback"]
    harness.hevy.codes["abc"] = "u1"
    done = await browser.get("/api/auth/hevy/callback", params={"code": "abc", "state": query["state"][0]})
    assert done.status_code == 302 and done.headers["location"] == "/?connected=1"
    cookie = next(c for c in done.headers.get_list("set-cookie") if c.startswith("sa_session="))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    session = (await browser.get("/api/session")).json()
    assert session["authenticated"] and session["username"] == "name-u1" and not session["is_demo"]
    assert session["units"] == "imperial" and session["body_measurements_consent"]
    async with harness.services.sessions() as db:
        row = await db.scalar(select(OAuthToken))
    assert "access-1" not in row.access_token and "refresh-1" not in row.refresh_token


async def test_body_weight_can_be_allowed_later_and_taken_back(harness):
    """Neither may cost the user what is stored about them."""
    harness.hevy.workouts["u1"] = data.history(3, datetime.now(UTC))
    harness.hevy.weights["u1"] = [data.body_measurement("2026-12-01", 90)]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    await browser.post("/api/sync")

    async def stored():
        mine = (await browser.get("/api/me/export")).json()
        return len(mine["workouts"]), len(mine["body_weights"]), mine["account"]["body_measurements_consent"]

    assert await stored() == (3, 0, False)
    started = await browser.get("/api/auth/hevy/start?measurements=1")
    harness.hevy.codes["again"] = "u1"
    state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
    await browser.get("/api/auth/hevy/callback", params={"code": "again", "state": state})
    browser.headers["X-CSRF-Token"] = (await browser.get("/api/session")).json()["csrf_token"]
    await browser.post("/api/sync")
    assert await stored() == (3, 1, True)
    assert (await browser.patch("/api/me", json={"body_measurements_consent": True})).status_code == 422
    stopped = await browser.patch("/api/me", json={"body_measurements_consent": False})
    assert not stopped.json()["body_measurements_consent"]
    await browser.post("/api/sync")
    assert await stored() == (3, 0, False)

async def test_state_must_match_this_browser(harness):
    victim, attacker = harness.browser(), harness.browser()
    started = await attacker.get("/api/auth/hevy/start")
    state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
    harness.hevy.codes["abc"] = "attacker"
    params = {"code": "abc", "state": state}
    without_cookie = await victim.get("/api/auth/hevy/callback", params=params)
    await victim.get("/api/auth/hevy/start")
    other_cookie = await victim.get("/api/auth/hevy/callback", params=params)
    for response in (without_cookie, other_cookie):
        assert response.headers["location"] == "/?auth_error=state_mismatch"
    assert not (await victim.get("/api/session")).json()["authenticated"]
    assert harness.hevy.requests == []


async def test_denied_and_bad_code(harness):
    browser = harness.browser()
    denied = await browser.get("/api/auth/hevy/callback?error=access_denied")
    assert denied.headers["location"] == "/?auth_error=access_denied"
    started = await browser.get("/api/auth/hevy/start")
    state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
    bad = await browser.get("/api/auth/hevy/callback", params={"code": "expired", "state": state})
    assert bad.headers["location"] == "/?auth_error=exchange_failed"


async def test_authorization_code_stays_out_of_the_access_log(harness, caplog):
    logger = logging.getLogger("uvicorn.access")
    with caplog.at_level(logging.INFO, logger=logger.name):
        target = "/api/auth/hevy/callback?code=secret&state=s"
        logger.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", target, "1.1", 302)
    assert "secret" not in caplog.text and "/api/auth/hevy/callback" in caplog.text


async def test_not_configured(tmp_path):
    async with running(make_settings(tmp_path, hevy_client_id="", hevy_client_secret="")) as harness:
        browser = harness.browser()
        assert (await browser.get("/api/auth/hevy/start")).headers["location"] == "/?auth_error=not_configured"
        assert not (await browser.get("/api/session")).json()["hevy_configured"]
        unsigned = await browser.post("/api/hevy/webhook", content=b"{}", headers={"hevy-signature": "sha256="})
        assert unsigned.status_code == 401


async def test_concurrent_refresh_uses_each_refresh_token_once(harness):
    await harness.browser().connect(harness.hevy, "u1")
    await expire(harness)
    owner = await user_id(harness)
    tokens = await asyncio.gather(*(harness.services.oauth.access_token(owner) for _ in range(12)))
    assert set(tokens) == {"access-2"}
    assert harness.hevy.issued == 2


async def test_rejected_access_token_is_refreshed_and_the_call_repeated(harness):
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    harness.hevy.expire_access_tokens()
    harness.hevy.workouts["u1"] = [data.simple_workout("w1")]
    assert (await browser.post("/api/sync")).json()["workouts"] == 1
    assert harness.hevy.issued == 2


# The documentation does not say how a rejected refresh looks, so the common shapes must all count.
@pytest.mark.parametrize("rejection", [
    (401, {"error": "invalid_grant"}), (400, {"error": "invalid_grant"}), (401, None)])
async def test_revoked_in_hevy_purges_everything(harness, rejection):
    harness.hevy.rejection = rejection
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1", measurements=1)
    harness.hevy.workouts["u1"], harness.hevy.routines["u1"] = [data.simple_workout("w1")], [data.routine()]
    await browser.post("/api/sync")
    harness.hevy.revoke("u1")
    response = await browser.post("/api/sync")
    assert response.status_code == 401 and response.json()["code"] == "hevy_disconnected"
    assert set((await harness.row_counts()).values()) == {0}
    assert not (await browser.get("/api/session")).json()["authenticated"]


@pytest.mark.parametrize("how", ["client", "outage", "limit"])
async def test_our_problems_and_outages_never_purge(harness, how):
    await harness.browser().connect(harness.hevy, "u1")
    await expire(harness)
    if how == "client":
        harness.hevy.client_error = "invalid_client"
    else:
        harness.hevy.fail_with["/api/token"] = 503 if how == "outage" else 429
    owner = await user_id(harness)
    with pytest.raises(AppError) as error:
        await harness.services.oauth.access_token(owner)
    assert not isinstance(error.value, HevyDisconnected)
    assert (await harness.row_counts())["oauth_tokens"] == 1


async def test_reconnecting_without_measurements_deletes_body_weights(harness):
    harness.hevy.weights["u1"] = [data.body_measurement("2026-11-01", 90.5)]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1", measurements=1)
    assert (await browser.post("/api/sync")).json()["body_weights"] == 1
    exported = (await browser.get("/api/me/export")).json()
    assert exported["body_weights"] == [{"day": "2026-11-01", "weight_kg": 90.5}]
    await browser.connect(harness.hevy, "u1", measurements=0)
    assert (await browser.get("/api/me/export")).json()["body_weights"] == []
    harness.hevy.requests.clear()
    await browser.post("/api/sync")
    assert "/v1/body_measurements" not in harness.hevy.paths()
    assert (await harness.row_counts())["users"] == 1
