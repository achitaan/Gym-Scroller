import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from second_attempt.errors import HevyKeyLost
from second_attempt.security import TokenVault
from second_attempt.storage.models import OAuthToken

from ..platform.conftest import make_settings, running

OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()


async def stored(harness) -> OAuthToken:
    async with harness.services.sessions() as db:
        return await db.scalar(select(OAuthToken))


async def test_key_rotation_moves_stored_tokens_to_the_new_key(tmp_path):
    async with running(make_settings(tmp_path, token_key=OLD)) as harness:
        await harness.browser().connect(harness.hevy, "u1")
        before = Fernet(OLD).decrypt((await stored(harness)).access_token)
    async with running(make_settings(tmp_path, token_key=f"{NEW}, {OLD}")) as harness:
        row = await stored(harness)
    assert Fernet(NEW).decrypt(row.access_token) == before
    assert Fernet(NEW).decrypt(row.refresh_token) != before


async def test_lost_key_asks_to_reconnect_and_keeps_the_data(tmp_path):
    async with running(make_settings(tmp_path, token_key=OLD)) as harness:
        browser = harness.browser()
        await browser.connect(harness.hevy, "u1")
        cookies, token = browser.cookies, browser.headers["X-CSRF-Token"]
    async with running(make_settings(tmp_path, token_key=NEW)) as harness:
        browser = harness.browser()
        browser.cookies, browser.headers["X-CSRF-Token"] = cookies, token
        answer = await browser.post("/api/sync")
        assert answer.status_code == 409 and answer.json()["code"] == "hevy_key_lost"
        assert (await harness.row_counts())["users"] == 1
        await browser.connect(harness.hevy, "u1")
        assert (await browser.post("/api/sync")).status_code == 200


def test_vault_refuses_tampered_tokens(tmp_path):
    vault = TokenVault(make_settings(tmp_path, token_key=OLD))
    sealed = vault.seal("token")
    assert vault.open(sealed) == "token"
    with pytest.raises(HevyKeyLost):
        vault.open(sealed[:-4] + "AAA=")


def test_public_server_refuses_the_development_key(tmp_path):
    make_settings(tmp_path).check()
    with pytest.raises(RuntimeError, match="SA_TOKEN_KEY is missing"):
        make_settings(tmp_path, public_url="https://app.example").check()
    with pytest.raises(ValueError):
        make_settings(tmp_path, env="prod")


@pytest.mark.parametrize(("name", "official"), [
    ("hevy_authorize_url", "https://hevy.com/oauth/authorize"), ("hevy_token_url", "https://hevy.com/api/token"),
    ("hevy_api_url", "https://api.hevyapp.com")])
def test_production_only_talks_to_hevy(tmp_path, name, official):
    production = {"env": "production", "token_key": NEW, "session_secret": "s" * 40,
                  "public_url": "https://app.example", "database_url": "postgresql://u:p@h/db"}
    make_settings(tmp_path, **production, **{name: official}).check()
    for other in ("http://localhost:9000", official.replace("hevy", "hevy-login"), official + ".evil.example"):
        with pytest.raises(RuntimeError, match=f"SA_{name.upper()} must be {official}"):
            make_settings(tmp_path, **production, **{name: other}).check()
        make_settings(tmp_path, **{name: other}).check()        # development may use the local stand-in
