"""An AI app signs a user in: the way it should go, and the ways somebody could try to abuse it."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from mcp.client import Client
from mcp.client.oauth import InMemoryOAuthStore, OAuthApp
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.middleware.auth_context import auth_context_var, get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver import MCPServer
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from second_attempt.ai import oauth
from second_attempt.ai.call import open_call
from second_attempt.ai.server import build
from second_attempt.contracts import CoachNote
from second_attempt.errors import AppError
from second_attempt.security import KNOWN_REGISTER
from second_attempt.storage import Repo, purge_expired
from second_attempt.storage.models import (
    AiClientRow,
    AiConnectionRow,
    AiRequestRow,
    AiTokenRow,
    User,
)

from ..fake_hevy import data
from .ai_app import CHATGPT, CLAUDE, MCP_HEADERS, App, query
from .conftest import Held, make_settings, running

LOCAL = "http://localhost:43123/callback"
RESOURCE = "http://localhost:8000/mcp"
PUBLIC = {"public_url": "https://app.example", "session_secret": "s" * 40,
          "token_key": "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="}
NOBODY = {"ai_requests": 0, "ai_connections": 0, "ai_tokens": 0}


def stub(services, provider) -> MCPServer:
    """Says who it was called for, so that these tests depend on the sign-in only."""
    server = MCPServer("stub", auth=oauth.auth_settings(services.settings), auth_server_provider=provider,
                       log_level=None, subscriptions=False)

    @server.tool()
    def who() -> str:
        token = get_access_token()
        return json.dumps({"user": token.subject, "scopes": token.scopes, "resource": token.resource, **token.claims})
    return server


@pytest.fixture(autouse=True)
def stub_server(monkeypatch):
    monkeypatch.setattr("second_attempt.main.ai_server.build", stub)


@pytest.fixture
async def user(harness):
    """A real Hevy user in a browser."""
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    return browser


async def change(harness, statement) -> None:
    async with harness.services.sessions() as db:
        await db.execute(statement)
        await db.commit()


async def purge(harness, now: datetime | None = None) -> None:
    async with harness.services.sessions() as db:
        await purge_expired(db, now or datetime.now(UTC))
        await db.commit()


async def ai_rows(harness) -> dict[str, int]:
    counts = {}
    async with harness.services.sessions() as db:
        for table in (AiRequestRow, AiConnectionRow, AiTokenRow):
            counts[table.__tablename__] = len((await db.scalars(select(table))).all())
    return counts


# ---------- the way it should go ----------
async def test_an_app_finds_out_how_to_sign_in(tmp_path):
    async with running(make_settings(tmp_path, **PUBLIC)) as harness:
        app = harness.browser()
        refused = await app.post("/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        challenge = refused.headers["www-authenticate"]
        assert refused.status_code == 401 and challenge.startswith("Bearer ")
        document = "https://app.example/.well-known/oauth-protected-resource/mcp"
        assert f'resource_metadata="{document}"' in challenge and "error=" not in challenge
        resource = (await app.get(document)).json()
        assert resource["resource"] == "https://app.example/mcp"
        assert resource["authorization_servers"] == ["https://app.example"]
        assert resource["scopes_supported"] == ["film", "training"]
        server = (await app.get("/.well-known/oauth-authorization-server")).json()
        assert server["issuer"] == "https://app.example"
        for name, path in (("authorization", "authorize"), ("token", "token"), ("registration", "register"),
                           ("revocation", "revoke")):
            assert server[f"{name}_endpoint"] == f"https://app.example/{path}"
        assert server["code_challenge_methods_supported"] == ["S256"]
        assert server["authorization_response_iss_parameter_supported"] is True
        assert "client_id_metadata_document_supported" not in server
        assert set(server["token_endpoint_auth_methods_supported"]) >= {"none", "client_secret_post"}
        for guess in ("openid-configuration", "oauth-protected-resource", "oauth-authorization-server/mcp"):
            missing = await app.get(f"/.well-known/{guess}")
            assert missing.status_code == 404 and missing.headers["content-type"] == "application/json"


async def test_the_sdk_client_signs_in_by_itself(harness, user):
    def network() -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(harness.app))
    client = OAuthApp("Claude Code", store=InMemoryOAuthStore(), http_client_factory=network,
                      redirect_uri="http://localhost:43123/{issuer_hash}/callback")
    auth = client.auth(RESOURCE, user_id="me")
    begun = await auth.start_authorization(session_id="tab")
    sent = await user.get(begun.url.removeprefix("http://localhost:8000"))
    request = query(sent.headers["location"])["request"]
    shown = (await user.get(f"/api/ai/requests/{request}")).json()
    assert (shown["app_name"], shown["kind"], shown["on_this_computer"]) == ("Claude Code", "other", True)
    answer = (await user.post(f"/api/ai/requests/{request}/approve", json={})).json()
    await client.finish_authorization(answer["redirect_to"], user_id="me", session_id="tab")
    async with (httpx2.AsyncClient(transport=httpx2.ASGITransport(harness.app), auth=auth) as http,
                Client(streamable_http_client(RESOURCE, http_client=http)) as mcp):
        for _ in range(2):
            result = json.loads((await mcp.call_tool("who", {})).content[0].text)
            assert result["scopes"] == ["film"] and result["app_name"] == "Claude Code (this computer)"
            await auth.refresh()
    await auth.delete_tokens()              # tells us too
    assert await ai_rows(harness) == NOBODY


async def test_the_real_tools_answer_a_signed_in_app(tmp_path, monkeypatch):
    monkeypatch.setattr("second_attempt.main.ai_server.build", build)
    async with running(make_settings(tmp_path)) as harness:
        browser = harness.browser()
        await browser.demo()
        app = await App(harness).connect(browser, training=True)
        answer = await app.call(tool="overview")
        assert answer.status_code == 200 and not answer.json()["result"]["isError"], answer.text


@pytest.mark.parametrize(("redirect", "kind"), [
    (CLAUDE, "claude"), ("https://claude.com/api/mcp/auth_callback", "claude"), (CHATGPT, "chatgpt"),
    ("https://chatgpt.com/connector_platform_oauth_redirect", "chatgpt")])
@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic"])
async def test_claude_and_chatgpt(harness, user, redirect, kind, method):
    app = App(harness, redirect)
    assert (await app.register(token_endpoint_auth_method=method)).status_code == 201
    assert bool(app.info.get("client_secret")) == (method != "none")
    if method == "client_secret_basic":
        app.http.auth = (app.info["client_id"], app.info.pop("client_secret"))
    request = await app.ask(user)
    shown = (await user.get(f"/api/ai/requests/{request}")).json()
    assert (shown["kind"], shown["returns_to"]) == (kind, urlsplit(redirect).hostname)
    assert shown["asks_training"] and not shown["on_this_computer"]
    assert (shown["training_blocked"] is None) == (kind == "claude")
    answer = await user.post(f"/api/ai/requests/{request}/approve", json={"share_training": kind == "claude"})
    back = answer.json()["redirect_to"]
    assert back.split("?")[0] == redirect and query(back)["state"] == "s t&ate"
    assert query(back)["iss"] == "http://localhost:8000"
    tokens = (await app.redeem(query(back)["code"])).json()
    scopes = ["film", "training"] if kind == "claude" else ["film"]
    assert (tokens["scope"], tokens["token_type"], tokens["expires_in"]) == (" ".join(scopes), "Bearer", 3600)
    app.http.auth = None
    async with harness.services.sessions() as db:
        owner = await db.scalar(select(User.id))
    who = await app.who()
    assert (who["user"], who["scopes"], who["resource"], who["kind"]) == (owner, scopes, RESOURCE, kind)
    overview = (await user.get("/api/ai")).json()
    connection = overview["connections"][0]
    assert connection["id"] == who["connection_id"] and connection["last_used_at"]
    name = {"claude": "Claude", "chatgpt": "ChatGPT"}[kind]         # whatever the app called itself
    assert (connection["app_name"], connection["shares_training"]) == (name, kind == "claude")
    assert overview["server_url"] == RESOURCE and not overview["reachable"]
    assert overview["training_kinds"] == ["claude"]


async def test_a_demo_lifter_may_share_everything_with_any_app(harness):
    browser = harness.browser()
    await browser.demo()
    assert (await browser.get("/api/ai")).json()["training_kinds"] == ["claude", "chatgpt", "other"]
    app = App(harness, CHATGPT)
    shown = (await browser.get(f"/api/ai/requests/{await app.ask(browser)}")).json()
    assert shown["training_blocked"] is None
    await app.connect(browser, training=True)
    assert (await app.who())["scopes"] == ["film", "training"]
    await change(harness, update(User).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert (await app.call()).status_code == 401         # at once, not when the purge comes by
    assert (await app.refresh()).json()["error"] == "invalid_grant"
    await purge(harness)
    assert (await harness.row_counts())["ai_tokens"] == (await harness.row_counts())["users"] == 0


async def test_training_needs_the_tick_and_the_question(harness, user):
    unticked = await App(harness).connect(user)
    assert (await unticked.who())["scopes"] == ["film"]
    modest = App(harness)
    shown = (await user.get(f"/api/ai/requests/{await modest.ask(user, scope='film')}")).json()
    assert not shown["asks_training"]
    await modest.connect(user, training=True, scope="film")
    assert modest.tokens["scope"] == "film"


async def test_signing_in_on_the_way(harness):
    browser, app = harness.browser(), App(harness)
    request = await app.ask(browser)
    unknown = await browser.get(f"/api/ai/requests/{request}")
    assert unknown.status_code == 401 and unknown.json()["code"] == "not_signed_in"
    started = await browser.get("/api/auth/hevy/start")
    back = urlsplit(harness.hevy.authorize(started.headers["location"], "u1"))
    done = await browser.get(f"{back.path}?{back.query}")
    assert done.headers["location"] == f"/connect-ai?request={request}&connected=1"
    assert (await browser.get(f"/api/ai/requests/{request}")).json()["app_name"] == "Claude"
    browser.headers["X-CSRF-Token"] = (await browser.get("/api/session")).json()["csrf_token"]
    cancelled = await browser.get("/api/auth/hevy/callback?error=access_denied")
    assert cancelled.headers["location"] == f"/connect-ai?request={request}&auth_error=access_denied"
    denied = (await browser.post(f"/api/ai/requests/{request}/deny")).json()["redirect_to"]
    assert denied.startswith(CLAUDE)
    assert query(denied) == {"error": "access_denied", "state": "s t&ate", "iss": "http://localhost:8000"}
    assert (await browser.get(f"/api/ai/requests/{request}")).status_code == 404
    await browser.connect(harness.hevy, "u1")               # nothing waits any more: back to the front page


async def test_a_program_on_this_computer_may_change_its_port(harness, user):
    app = App(harness, LOCAL)
    await app.register()
    app.redirect = "http://localhost:51999/callback"
    await app.connect(user)
    assert (await app.who())["kind"] == "other"
    for other in ("http://127.0.0.1:43123/callback", "http://localhost:43123/other", "https://localhost:43123/callback",
                  "http://localhost:43123/callback?x=1", "http://me@localhost:43123/callback",
                  "http://localhost.evil.example:43123/callback"):
        assert (await app.authorize(user, redirect_uri=other)).status_code == 400, other
    app = App(harness, "https://coach.example:8443/cb")
    await app.register()
    assert (await app.authorize(user, redirect_uri="https://coach.example:8444/cb")).status_code == 400


async def test_logging_out_keeps_the_connection_and_disconnecting_ends_it(harness, user):
    first, second = await App(harness).connect(user), await App(harness, CHATGPT).connect(user)
    await user.post("/api/auth/logout")
    assert (await first.call()).status_code == 200
    await user.connect(harness.hevy, "u1")
    assert (await first.call()).status_code == 200
    connections = (await user.get("/api/ai")).json()["connections"]
    assert [c["kind"] for c in connections] == ["chatgpt", "claude"]
    assert (await user.delete(f"/api/ai/connections/{connections[1]['id']}")).status_code == 204
    assert (await user.delete(f"/api/ai/connections/{connections[1]['id']}")).status_code == 404
    assert (await first.call()).status_code == 401 and (await second.call()).status_code == 200
    dead = await first.refresh()
    assert (dead.status_code, dead.json()["error"]) == (400, "invalid_grant")
    await user.post("/api/auth/disconnect")
    assert (await second.call()).status_code == 401 and (await second.refresh()).json()["error"] == "invalid_grant"
    assert await ai_rows(harness) == NOBODY


async def test_a_new_sign_in_of_the_same_app_replaces_the_old_one(harness, user):
    app = await App(harness).connect(user, training=True)
    old = app.tokens["access_token"]
    await app.connect(user)
    assert (await app.call(old)).status_code == 401 and (await app.who())["scopes"] == ["film"]
    assert len((await user.get("/api/ai")).json()["connections"]) == 1


async def test_ten_apps_are_enough(harness, user, monkeypatch):
    monkeypatch.setattr(oauth, "MAX_CONNECTIONS", 2)
    apps = [await App(harness).connect(user) for _ in range(2)]
    third = App(harness)
    request = await third.ask(user)
    full = await user.post(f"/api/ai/requests/{request}/approve", json={})
    assert full.status_code == 409 and full.json()["code"] == "too_many_ai_apps"
    await user.delete(f"/api/ai/connections/{(await apps[0].who())['connection_id']}")
    assert (await user.post(f"/api/ai/requests/{request}/approve", json={})).status_code == 200


async def test_notes_and_connections_are_exported_and_deleted(harness, user):
    app = await App(harness).connect(user)
    async with harness.services.sessions() as db:
        await Repo(db, await db.scalar(select(User.id))).save_note(CoachNote(
            id="n1", created_at=datetime.now(UTC), author="Claude", author_kind="claude", title="t", body="b",
            evidence=[]))
        await db.commit()
    assert (await user.get("/api/ai")).json()["notes"][0]["id"] == "n1"
    export = await user.get("/api/me/export")
    assert export.json()["coach_notes"][0]["body"] == "b"
    assert export.json()["ai_connections"][0]["app_name"] == "Claude"
    async with harness.services.sessions() as db:
        hashes = (await db.scalars(select(AiTokenRow.token_hash))).all()
    for hidden in (*hashes, *app.tokens.values(), app.info["client_id"]):
        assert str(hidden) not in export.text or hidden in ("film", "Bearer", 3600)
    assert (await user.delete("/api/ai/notes/n1")).status_code == 204
    assert (await user.delete("/api/ai/notes/n1")).status_code == 404


async def test_refreshing(harness, user):
    app = await App(harness).connect(user, training=True)
    first = app.tokens["refresh_token"]
    answers = [(await app.refresh(first)) for _ in range(6)]        # answers got lost, or it asked many times at once
    assert [a.status_code for a in answers] == [200] * 5 + [400]
    *others, last = (a.json() for a in answers[:5])
    for pair in others:             # all of them got there, and none is cut off in the middle of its work
        assert (await app.call(pair["access_token"])).status_code == 200
    assert (await app.who(last["access_token"]))["scopes"] == ["film", "training"]
    narrow = (await app.refresh(last["refresh_token"], scope="film")).json()
    assert narrow["scope"] == "film" and (await app.who(narrow["access_token"]))["scopes"] == ["film"]
    assert (await app.refresh(narrow["refresh_token"])).json()["scope"] == "film training"


# ---------- attacks ----------
@pytest.mark.parametrize("uris", [
    [], ["http://evil.example/cb"], ["javascript:alert(1)"], ["cursor://callback"], ["https://a.example/#x"],
    ["https://me:pw@a.example/"], ["http://localhost.evil.example/"], [CLAUDE, "http://10.0.0.1/"],
    [f"https://a.example/{n}" for n in range(11)], ["https://a.example/" + "x" * 2000], ["data:text/html,x"],
    [f"https://a.example/{n}" + "x" * 300 for n in range(7)]])
async def test_dangerous_redirects_cannot_be_registered(harness, uris):
    refused = await App(harness).register(redirect_uris=uris)
    assert refused.status_code == 400 and refused.json()["error"] in {"invalid_redirect_uri", "invalid_client_metadata"}
    async with harness.services.sessions() as db:
        assert (await db.scalars(select(AiClientRow))).all() == []


@pytest.mark.parametrize(("sent", "shown"), [
    ("Claude\u202e\u0000\nedualC", "Claude edualC"), ("x" * 500, "x" * 80), (None, "Unnamed app"),
    ("\u200b\u2066", "Unnamed app"), ("... !", "Unnamed app"),
    ("Second\u3164Attempt\u2800", "SecondAttempt"), ("\u3164\uffa0\u115f\u2800", "Unnamed app"),    # these look empty
    ("C\u034fla\ufe0fude \u2800 (you)", "Claude (you)"),
    ("\uff23laude \U0001d402\U0001d428\U0001d41d\U0001d41e", "Claude Code"),            # full width, mathematical
    ("Cla\u0443de", "Unnamed app"), ("\u0421laude Code", "Unnamed app"),            # a Cyrillic letter among Latin ones
    ("\u0422\u0440\u0435\u043d\u0435\u0440 AI", "\u0422\u0440\u0435\u043d\u0435\u0440 AI"),
    ("Zoe\u0308 \u7ec3", "Zo\u00eb \u7ec3"), ("Z" + "\u0301\u0316\u0317\u0318" * 9, "\u0179\u0316\u0317")])
async def test_an_app_cannot_break_the_page_with_its_name(harness, user, sent, shown):
    app = App(harness)
    await app.register(client_name=sent, logo_uri="https://evil.example/x.png", contacts=["x" * 10_000],
                       jwks={"keys": ["x" * 10_000]}, scope="film training film")
    assert app.info["client_name"] == shown and app.info["scope"] == "film training"
    assert not {"logo_uri", "contacts", "jwks"} & {k for k, v in app.info.items() if v}
    assert (await user.get(f"/api/ai/requests/{await app.ask(user)}")).json()["app_name"] == shown
    async with harness.services.sessions() as db:
        sealed = await db.scalar(select(AiClientRow.doc))
    assert len(sealed) < 2000 and app.info["client_id"] not in sealed


async def test_the_kind_comes_from_the_address_not_the_name(harness, user):
    app = App(harness, "https://claude.ai.evil.example/cb")
    request = await app.ask(user)
    shown = (await user.get(f"/api/ai/requests/{request}")).json()
    assert (shown["app_name"], shown["kind"], shown["returns_to"]) == ("Claude", "other", "claude.ai.evil.example")
    assert shown["training_blocked"]
    refused = await user.post(f"/api/ai/requests/{request}/approve", json={"share_training": True})
    assert refused.status_code == 403 and refused.json()["message"] == shown["training_blocked"]
    assert (await user.post(f"/api/ai/requests/{request}/approve", json={})).status_code == 200


@pytest.mark.parametrize(("address", "name", "asks_as", "known_as"), [
    ("https://coach.example/cb", "Second Attempt", "Second Attempt", "Second Attempt (coach.example)"),
    ("https://coach.example:8443/cb", "Claude", "Claude", "Claude (coach.example)"),
    ("https://xn--e1awd7f.example/cb", None, "Unnamed app", "Unnamed app (xn--e1awd7f.example)"),
    (f"https://{'a.' * 120}example/cb", "x" * 90, "x" * 80, f"{'x' * 80} (...{('a.' * 120 + 'example')[-100:]})"),
    (LOCAL, "Claude Code", "Claude Code", "Claude Code (this computer)"),
    ("http://127.0.0.1/cb", "You", "You", "You (this computer)"),
    ("http://[::1]/cb", "You", "You", "You (this computer)"),
    (CLAUDE, "Second Attempt", "Second Attempt", "Claude"), (CHATGPT, "You", "You", "ChatGPT")])
async def test_an_unknown_app_is_always_named_with_its_address(harness, user, address, name, asks_as, known_as):
    app = App(harness, address)
    await app.register(client_name=name)
    request = await app.ask(user)
    asked = (await user.get(f"/api/ai/requests/{request}")).json()
    assert asked["app_name"] == asks_as and address.startswith(f"{urlsplit(address).scheme}://{asked['returns_to']}")
    await user.post(f"/api/ai/requests/{request}/approve", json={})
    [connection] = (await user.get("/api/ai")).json()["connections"]
    assert connection["app_name"] == known_as and len(known_as) <= 200          # as much as a test or an edit can store


VENDOR_PAGES = [
    "https://claude.com/redirect/https://evil.example/cb", "https://claude.com/api/mcp/auth_callback/",
    "https://platform.claude.com/api/mcp/auth_callback", "https://claude.ai/redirect",
    "https://claude.ai:8443/api/mcp/auth_callback", f"{CLAUDE}/", f"{CLAUDE}?to=x",
    "https://claude.ai./api/mcp/auth_callback", "https://www.claude.ai/api/mcp/auth_callback",
    "https://chatgpt.com/", f"{CHATGPT}/more", f"{CHATGPT}?x=1", "https://chatgpt.com/connector/oauth/",
    "https://chatgpt.com/connector/oauth/a%2Fb", "https://chat.openai.com/connector/oauth/abc",
    "https://openai.com/cb"]


@pytest.mark.parametrize("address", VENDOR_PAGES)
async def test_a_page_of_a_vendor_is_not_their_ai_app(harness, user, address):
    """It could pass the code on to anybody."""
    app = App(harness, address)
    refused = await app.register()
    assert (refused.status_code, refused.json()["error"]) == (400, "invalid_redirect_uri")
    assert "Claude or ChatGPT" in refused.json()["error_description"]
    assert (await app.register(redirect_uris=[CLAUDE, address])).status_code == 400
    request = await App(harness).ask(user)      # one that was stored under other rules
    async with harness.services.sessions() as db:
        row = await db.scalar(select(AiRequestRow))
        row.doc = {**row.doc, "redirect_uri": address}
        await db.commit()
    shown = (await user.get(f"/api/ai/requests/{request}")).json()
    assert shown["kind"] == "other" and shown["training_blocked"]
    refused = await user.post(f"/api/ai/requests/{request}/approve", json={"share_training": True})
    assert refused.status_code == 403


async def test_scopes_are_stored_once_each(harness, user):
    app = App(harness)
    await app.ask(user, scope="training film " * 1000)
    async with harness.services.sessions() as db:
        assert (await db.scalar(select(AiRequestRow))).doc["scopes"] == ["film", "training"]


async def test_a_wrong_authorization_request_goes_nowhere(harness, user):
    app = App(harness)
    await app.register()
    foreign = await app.authorize(user, redirect_uri="https://evil.example/cb")
    unknown = await app.authorize(user, client_id="00000000-0000-0000-0000-000000000000")
    strange = await app.authorize(user, client_id="\0' or 1=1")
    for refused in (foreign, unknown, strange):
        assert refused.status_code == 400 and "location" not in refused.headers
    for changes, error in (({"resource": "https://other.example/mcp"}, "invalid_target"),
                           ({"scope": "film admin"}, "invalid_scope"), ({"code_challenge": None}, "invalid_request"),
                           ({"code_challenge": "short"}, "invalid_request"), ({"state": "x" * 2001}, "invalid_request"),
                           ({"code_challenge_method": "plain"}, "invalid_request"),
                           ({"response_type": "token"}, "unsupported_response_type"),
                           ({"client_id": None}, "invalid_request")):
        refused = await app.authorize(user, **changes)
        assert refused.status_code == 400 and "location" not in refused.headers, changes
        assert refused.json()["error"] == error and refused.json()["error_description"], changes
        assert "set-cookie" not in refused.headers
    assert (await ai_rows(harness))["ai_requests"] == 0


async def test_a_browser_is_never_sent_to_an_address_the_user_has_not_agreed_to(harness, user):
    """Anyone can register an app, so an error sent back to the app would be a redirect to wherever they like."""
    app = App(harness, "https://evil.example/cb")
    await app.register()
    user.headers["accept"] = "text/html,application/xhtml+xml,*/*;q=0.8"
    ours = "http://localhost:8000/connect-ai?problem="
    for changes, problem in (({"code_challenge": None}, "bad_request"), ({"response_type": "x"}, "bad_request"),
                             ({"scope": "admin"}, "bad_request"), ({"redirect_uri": CLAUDE}, "bad_request"),
                             ({"client_id": None}, "bad_request"), ({"client_id": "\0"}, "unknown_app"),
                             ({"client_id": "00000000-0000-0000-0000-000000000000"}, "unknown_app")):
        refused = await app.authorize(user, **changes)
        assert (refused.status_code, refused.headers["location"]) == (302, ours + problem), changes
        assert "set-cookie" not in refused.headers
    posted = await app.authorize(user, "POST")          # no app does this, and an address cannot hold as much
    assert (posted.status_code, posted.headers["location"]) == (302, f"{ours}bad_request")
    denied = (await user.post(f"/api/ai/requests/{await app.ask(user)}/deny")).json()["redirect_to"]
    assert denied.startswith("https://evil.example/cb?error=access_denied")         # the user has decided
    harness.services.address_quotas["/authorize"].limit = 0
    crowded = await app.authorize(user)
    assert (crowded.status_code, crowded.headers["location"]) == (302, f"{ours}too_many")
    assert (await ai_rows(harness))["ai_requests"] == 0


async def test_another_browser_cannot_decide(harness, user):
    attacker, app = harness.browser(), App(harness, "https://evil.example/cb")
    await attacker.connect(harness.hevy, "attacker")
    request = await app.ask(attacker)
    for call in (user.get(f"/api/ai/requests/{request}"), user.post(f"/api/ai/requests/{request}/deny"),
                 user.post(f"/api/ai/requests/{request}/approve", json={})):
        assert (await call).status_code == 404
    own = await App(harness).ask(user)
    assert (await user.post(f"/api/ai/requests/{request}/approve", json={})).status_code == 404
    assert (await user.get(f"/api/ai/requests/{own}")).status_code == 200
    assert (await attacker.get(f"/api/ai/requests/{request}")).status_code == 200


async def test_a_decision_needs_sign_in_csrf_and_an_open_request(harness, user):
    app = App(harness)
    request = await app.ask(user)
    token = user.headers.pop("X-CSRF-Token")
    for method, path in (("POST", f"requests/{request}/approve"), ("POST", f"requests/{request}/deny"),
                         ("DELETE", "connections/x"), ("DELETE", "notes/x")):
        refused = await user.request(method, f"/api/ai/{path}", json={"share_training": True})
        assert refused.status_code == 403 and refused.json()["code"] == "csrf"
        assert (await harness.browser().request(method, f"/api/ai/{path}", json={})).status_code == 401
    user.headers["X-CSRF-Token"] = token
    await change(harness, update(AiRequestRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert (await user.post(f"/api/ai/requests/{request}/approve", json={})).status_code == 404
    again = await app.ask(user)
    both = await asyncio.gather(*(user.post(f"/api/ai/requests/{again}/approve", json={}) for _ in range(3)))
    assert sorted(r.status_code for r in both) == [200, 404, 404]


async def test_a_code_is_worth_nothing_to_others(harness, user):
    app, thief = App(harness), App(harness)
    await thief.register()
    code = await app.allowed(user)
    assert (await thief.redeem(code, code_verifier=app.verifier)).json()["error"] == "invalid_grant"
    assert (await app.redeem(code, code_verifier="wrong" * 10)).json()["error"] == "invalid_grant"
    assert (await app.redeem(code, redirect_uri="https://evil.example/cb")).status_code == 400
    assert (await app.redeem("made-up")).json()["error"] == "invalid_grant"
    assert (await app.call(code)).status_code == 401
    assert (await app.refresh(code)).json()["error"] == "invalid_grant"
    assert (await app.redeem(code)).status_code == 200              # none of that used it up
    assert (await thief.refresh(app.tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await app.call(app.tokens["refresh_token"])).status_code == 401
    assert (await app.call()).status_code == 200


async def test_a_secret_client_needs_its_secret(harness, user):
    app = App(harness)
    await app.register(token_endpoint_auth_method="client_secret_post")
    code = await app.allowed(user)
    for wrong in ("wrong", ""):
        refused = await app.redeem(code, client_secret=wrong)
        assert (refused.status_code, refused.json()["error"]) == (401, "invalid_client")
    assert (await app.redeem(code)).status_code == 200


async def test_a_code_used_twice_ends_the_connection(harness, user):
    app = App(harness)
    code = await app.allowed(user)
    assert (await app.redeem(code)).status_code == 200
    replayed = await app.redeem(code)
    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await app.call()).status_code == 401 and (await app.refresh()).status_code == 400
    code = await app.allowed(user)
    race = await asyncio.gather(*(app.redeem(code) for _ in range(4)))
    assert sorted(r.status_code for r in race) == [200, 400, 400, 400]
    late = await app.allowed(user)
    await change(harness, update(AiTokenRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert (await app.redeem(late)).json()["error"] == "invalid_grant"


async def test_an_old_refresh_token_ends_the_connection(harness, user):
    app = await App(harness).connect(user)
    stolen = app.tokens["refresh_token"]
    fresh = (await app.refresh()).json()
    await change(harness, update(AiTokenRow).where(AiTokenRow.used_at.is_not(None), AiTokenRow.purpose == "refresh")
                 .values(used_at=datetime.now(UTC) - timedelta(seconds=61)))
    replayed = await app.refresh(stolen)
    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await app.call(fresh["access_token"])).status_code == 401
    assert (await app.refresh(fresh["refresh_token"])).json()["error"] == "invalid_grant"


@pytest.mark.parametrize("faster", ["app", "thief"])
async def test_of_two_pairs_from_one_token_only_one_lives_on(harness, user, faster):
    """Within the minute nobody can tell a thief from a retry. The next refresh can."""
    app = await App(harness).connect(user)
    stolen = app.tokens["refresh_token"]
    pairs = {"app": (await app.refresh()).json(), "thief": (await app.refresh(stolen)).json()}
    slower = pairs.pop("thief" if faster == "app" else "app")
    app.tokens = (await app.refresh(pairs[faster]["refresh_token"])).json()
    assert (await app.call()).status_code == 200
    replayed = await app.refresh(slower["refresh_token"])
    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await app.call()).status_code == 401 and await ai_rows(harness) == NOBODY


async def test_spent_refresh_tokens_do_not_pile_up(harness, user, monkeypatch):
    monkeypatch.setattr(oauth, "MAX_SPENT", 3)
    app = await App(harness).connect(user)
    for _ in range(8):
        app.tokens = (await app.refresh()).json()
    async with harness.services.sessions() as db:
        refresh = select(func.count()).select_from(AiTokenRow).where(AiTokenRow.purpose == "refresh")
        assert await db.scalar(refresh) <= 5
    assert (await app.refresh()).status_code == 200


async def test_a_second_refresh_after_the_new_pair_was_refreshed_ends_the_connection(harness, user):
    app = await App(harness).connect(user)
    stolen = app.tokens["refresh_token"]
    app.tokens = (await app.refresh()).json()
    app.tokens = (await app.refresh()).json()
    replayed = await app.refresh(stolen)
    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert (await app.call()).status_code == 401 and await ai_rows(harness) == NOBODY


async def test_expired_tokens(harness, user):
    app = await App(harness).connect(user)
    await change(harness, update(AiTokenRow).where(AiTokenRow.purpose == "access")
                 .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    expired = await app.call()
    assert expired.status_code == 401 and 'error="invalid_token"' in expired.headers["www-authenticate"]
    app.tokens = (await app.refresh()).json()
    assert (await app.call()).status_code == 200
    await change(harness, update(AiTokenRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert (await app.refresh()).json()["error"] == "invalid_grant"
    await purge(harness)
    assert (await user.get("/api/ai")).json()["connections"] == []


async def test_a_stricter_policy_reaches_existing_connections(harness, user):
    app = await App(harness).connect(user, training=True)
    harness.services.settings.ai_training_apps = ""
    assert (await app.who())["scopes"] == ["film"]
    fresh = await app.refresh(scope="film training")        # an app may repeat what it was granted once
    assert fresh.json()["scope"] == "film" and (await app.who(fresh.json()["access_token"]))["scopes"] == ["film"]


async def test_users_cannot_touch_each_others_connections(harness, user):
    app, other = await App(harness).connect(user), harness.browser()
    await other.demo()
    connection = (await app.who())["connection_id"]
    assert (await other.delete("/api/ai/connections/%00")).status_code == 422
    assert (await other.delete(f"/api/ai/connections/{connection}")).status_code == 404
    assert (await other.get("/api/ai")).json()["connections"] == []
    assert (await app.call()).status_code == 200


async def test_an_app_can_revoke_its_own_tokens_only(harness, user):
    app, other = await App(harness).connect(user), App(harness)
    await other.register()
    for name in ("access_token", "refresh_token"):
        form = {"client_id": other.info["client_id"], "token": app.tokens[name], "token_type_hint": name}
        assert (await other.http.post("/revoke", data=form)).status_code == 200
    assert (await app.call()).status_code == 200
    await app.http.post("/revoke", data={"client_id": app.info["client_id"], "token": app.tokens["refresh_token"]})
    assert (await app.call()).status_code == 401 and await ai_rows(harness) == NOBODY


async def test_leaving_hevy_ends_every_connection(harness, user):
    app = await App(harness).connect(user, training=True)
    harness.hevy.workouts["u1"] = [data.simple_workout("w1")]
    harness.hevy.revoke("u1")
    assert (await user.post("/api/sync")).json()["code"] == "hevy_disconnected"
    assert (await app.call()).status_code == 401 and (await app.refresh()).json()["error"] == "invalid_grant"
    assert await ai_rows(harness) == NOBODY


# ---------- limits, headers, logs, upkeep ----------
async def test_limits_per_address_and_per_user(harness, user):
    services = harness.services
    app, other = await App(harness).connect(user), harness.browser()
    await other.demo()
    second = await App(harness).connect(other)
    services.user_quotas["POST /mcp"].limit = 2
    first, second_call, refused = [await app.call() for _ in range(3)]
    assert (first.status_code, second_call.status_code, refused.status_code) == (200, 200, 429)
    assert refused.headers["retry-after"] == "60"
    assert (await second.call()).status_code == 200 and (await user.get("/api/ai")).status_code == 200
    for path in ("/register", "/token", "/revoke", "/authorize"):
        services.address_quotas[path].limit = 0
        method = "GET" if path == "/authorize" else "POST"
        crowded = await app.http.request(method, path)
        assert crowded.status_code == 429 and crowded.headers["retry-after"], path
        assert crowded.headers["cache-control"] == "no-store"
    services.address_quotas["/register"].limit = 200
    spoofed = {"x-forwarded-for": "203.0.113.9, 198.51.100.7"}
    hits = services.address_quotas["/register"]._hits
    await app.http.post("/register", headers=spoofed, json={})
    assert "198.51.100.7" in hits and "203.0.113.9" not in hits


async def test_one_user_runs_a_few_calls_at_a_time(harness, user):
    app = await App(harness).connect(user)
    answers = await asyncio.gather(*(app.call() for _ in range(12)))
    assert {a.status_code for a in answers} == {200}


async def test_popups_caching_and_cookies(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<html>app</html>")
    async with running(make_settings(tmp_path, **PUBLIC)) as harness:
        browser = harness.browser()
        await browser.demo()
        assert (await browser.get("/api/ai")).json()["reachable"]
        app = App(harness)
        await app.register()
        sent = await app.authorize(browser)
        cookie = sent.headers["set-cookie"]
        assert cookie.startswith("__Host-sa_ai_request=") and "Domain" not in cookie
        assert {"Secure", "HttpOnly", "Path=/", "SameSite=lax", "Max-Age=600"} <= set(cookie.split("; "))
        assert sent.headers["location"].startswith("https://app.example/connect-ai?request=")
        page = await browser.get(sent.headers["location"])
        started = await browser.get("/api/auth/hevy/start")
        returned = await browser.get("/api/auth/hevy/callback")
        for response in (sent, page, started, returned):
            assert response.headers["cross-origin-opener-policy"] == "unsafe-none"
        for path in ("/", "/api/ai", "/connect-ai-x"):
            assert (await browser.get(path)).headers["cross-origin-opener-policy"] == "same-origin"
        answer = await browser.post(f"/api/ai/requests/{query(sent.headers['location'])['request']}/approve", json={})
        assert 'sa_ai_request=""' in answer.headers["set-cookie"]
        redeemed = await app.redeem(query(answer.json()["redirect_to"])["code"])
        for response in (redeemed, await app.register(), await app.call(), await app.call("wrong")):
            assert response.headers["cache-control"] == "no-store" and "set-cookie" not in response.headers


async def test_codes_and_tokens_stay_out_of_the_logs(harness, user, caplog):
    with caplog.at_level(logging.DEBUG):
        for chatty in ("httpx", "httpx2", "mcp"):
            assert logging.getLogger(chatty).getEffectiveLevel() == logging.WARNING
        app = App(harness)
        code = await app.allowed(user)
        await app.redeem(code)
        await app.call()
        await app.refresh("wrong-" + app.tokens["refresh_token"])
        await app.redeem(code)
    for secret in (code, app.tokens["access_token"], app.tokens["refresh_token"], app.verifier):
        assert secret not in caplog.text


async def test_the_public_address_may_be_spelled_differently(tmp_path):
    async with running(make_settings(tmp_path, **{**PUBLIC, "public_url": "https://App.Example:443/"})) as harness:
        browser = harness.browser()
        await browser.demo()
        app = App(harness)
        resource = (await app.http.get("/.well-known/oauth-protected-resource/mcp")).json()
        server = (await app.http.get("/.well-known/oauth-authorization-server")).json()
        app.resource = resource["resource"]
        request = await app.ask(browser)
        answer = (await browser.post(f"/api/ai/requests/{request}/approve", json={})).json()["redirect_to"]
        assert server["issuer"] == query(answer)["iss"] == "https://app.example" == resource["authorization_servers"][0]
        await app.redeem(query(answer)["code"])
        assert (await app.call()).status_code == 200


async def test_a_plain_http_address_runs_without_ai_apps(tmp_path):
    async with running(make_settings(tmp_path, public_url="http://192.168.1.20:8000")) as harness:
        browser = harness.browser()
        await browser.demo()
        overview = (await browser.get("/api/ai")).json()
        assert not overview["reachable"] and overview["connections"] == []
        assert (await browser.get("/.well-known/oauth-authorization-server")).status_code == 404


async def test_last_use_is_written_at_most_once_a_minute(harness, user):
    app = await App(harness).connect(user)

    async def seen() -> str:
        return (await user.get("/api/ai")).json()["connections"][0]["last_used_at"]
    assert await seen() is None
    await app.call()
    first = await seen()
    await app.call()
    assert first and await seen() == first
    await change(harness, update(AiConnectionRow).values(last_used_at=datetime.now(UTC) - timedelta(seconds=61)))
    await app.call()
    assert await seen() > first


async def test_large_bodies_are_refused(harness, user):
    app = await App(harness).connect(user)
    form, headers = {"content-type": "application/x-www-form-urlencoded"}, {
        **MCP_HEADERS, "content-type": "application/json", "authorization": f"Bearer {app.tokens['access_token']}"}
    for path, size, sent in (("/token", 65_000, form), ("/revoke", 65_000, form), ("/register", 65_000, headers),
                             ("/mcp", 260_000, headers)):
        assert (await app.http.post(path, content=b"x" * size, headers=sent)).status_code == 413, path
        assert (await app.http.post(path, content=b"x" * 60_000, headers=sent)).status_code in (400, 401), path


def held_call(app: App, tool: str = "who", **arguments) -> Held:
    return Held(app.http, "/mcp", json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}).encode(),
        {**MCP_HEADERS, "content-type": "application/json", "authorization": f"Bearer {app.tokens['access_token']}"})


async def test_a_body_that_never_ends_is_given_up(harness, user, monkeypatch):
    app = await App(harness).connect(user)
    monkeypatch.setattr("second_attempt.security.BODY_PATIENCE_S", 0.1)
    form = {"content-type": "application/x-www-form-urlencoded"}
    held = [held_call(app), *(Held(app.http, path, b"client_id=" + b"x" * 100, form)
                              for path in ("/token", "/register", "/revoke", "/api/meet/plan"))]
    for request in held:
        answer = await asyncio.wait_for(asyncio.shield(request.answer), 5)
        assert answer.status_code == 408 and answer.headers["connection"] == "close"
    assert (await app.call()).status_code == 200


async def test_unfinished_requests_of_one_app_do_not_block_another(harness, user):
    stuck, other = await App(harness).connect(user), await App(harness, CHATGPT).connect(user)
    held = [held_call(stuck) for _ in range(4)]
    await asyncio.sleep(0.1)
    assert (await asyncio.wait_for(other.call(), 5)).status_code == 200
    assert [(await request.finish()).status_code for request in held] == [200] * 4


async def test_disconnecting_also_stops_what_is_still_on_its_way(tmp_path, monkeypatch):
    monkeypatch.setattr("second_attempt.main.ai_server.build", build)
    async with running(make_settings(tmp_path)) as harness:
        browser = harness.browser()
        await browser.demo()
        app = await App(harness).connect(browser, training=True)
        routine = (await browser.get("/api/routines")).json()[0]["id"]
        held = [held_call(app, "get_routine", routine_id=routine) for _ in range(2)]
        assert not (await held[0].finish()).json()["result"]["isError"]
        connection = (await browser.get("/api/ai")).json()["connections"][0]["id"]
        await browser.delete(f"/api/ai/connections/{connection}")
        late = (await held[1].finish()).json()["result"]
        assert late["isError"] and "This connection has ended" in late["content"][0]["text"]


async def test_nothing_is_stored_for_an_app_that_was_disconnected_meanwhile(harness, user):
    """A tool can wait for Hevy for a while."""
    app = await App(harness).connect(user, training=True)
    signed_in = await oauth.Provider(harness.services).load_access_token(app.tokens["access_token"])
    before = auth_context_var.set(AuthenticatedUser(signed_in))
    note = CoachNote(id="n1", created_at=datetime.now(UTC), author="Claude", author_kind="claude", title="t", body="b",
                     evidence=[])
    try:
        async with open_call(harness.services) as call:
            assert call.training
            await call.repo.save_note(note)
            await call.ctx.db.commit()
            await change(harness, update(AiConnectionRow).values(shares_training=False))
            async with open_call(harness.services) as narrower:
                assert not narrower.training            # by the connection, not by the token alone
            await user.delete(f"/api/ai/connections/{call.connection_id}")
            await call.repo.save_note(note.model_copy(update={"id": "n2"}))
            with pytest.raises(AppError, match="This connection has ended"):
                await call.ctx.db.commit()
    finally:
        auth_context_var.reset(before)
    assert [n["id"] for n in (await user.get("/api/ai")).json()["notes"]] == ["n1"]


async def test_one_app_has_one_connection_per_user(harness, user):
    app = await App(harness).connect(user)
    async with harness.services.sessions() as db:
        first = await db.scalar(select(AiConnectionRow))
        db.add(AiConnectionRow(id="twin", user_id=first.user_id, client_id=first.client_id, app_name="x", kind="other",
                               returns_to="x", shares_training=False, created_at=datetime.now(UTC)))
        with pytest.raises(IntegrityError):
            await db.commit()
    both = [App(harness), App(harness)]
    for tab in both:                # the same app, asked for twice from two browsers
        tab.info = app.info
    second = harness.browser()
    await second.connect(harness.hevy, "u1")
    requests = [(user, await both[0].ask(user)), (second, await both[1].ask(second))]
    answers = await asyncio.gather(*(b.post(f"/api/ai/requests/{r}/approve", json={}) for b, r in requests))
    assert [a.status_code for a in answers] == [200, 200]
    assert (await ai_rows(harness))["ai_connections"] == 1


async def test_a_connection_that_got_in_first_is_an_answer_not_a_crash(harness, user, monkeypatch):
    """Without the lock, which SQLite does not have, or with a registration that is removed at this moment."""
    request, original = await App(harness).ask(user), oauth._close

    async def close(ctx, row):
        await original(ctx, row)
        await ctx.db.execute(delete(AiClientRow))
    monkeypatch.setattr(oauth, "_close", close)
    late = await user.post(f"/api/ai/requests/{request}/approve", json={})
    assert (late.status_code, late.json()["code"]) == (404, "not_found")


async def test_only_unused_registrations_are_forgotten(harness, user):
    used, unused = await App(harness).connect(user), App(harness)
    await unused.register()
    now = datetime.now(UTC)
    await purge(harness, now + timedelta(days=6))
    assert (await unused.authorize(user)).status_code == 302
    await change(harness, update(AiRequestRow).values(expires_at=now))
    await purge(harness, now + timedelta(days=8))
    gone = await unused.authorize(user, client_id=unused.info["client_id"])
    assert gone.status_code == 400 and "Register it again" in gone.json()["error_description"]
    assert (await used.refresh()).status_code == 200
    unknown = await unused.refresh("x")
    assert (unknown.status_code, unknown.json()["error"]) == (401, "invalid_client")        # Claude registers again


def from_network(harness, address: str, redirect: str = CLAUDE) -> App:
    app = App(harness, redirect)
    app.http.headers["x-forwarded-for"] = address
    return app


async def registered(harness, app: App) -> bool:
    async with harness.services.sessions() as db:
        return await db.get(AiClientRow, app.info["client_id"]) is not None


async def test_a_flood_of_registrations_only_pushes_itself_out(harness, user, monkeypatch):
    monkeypatch.setattr("second_attempt.storage.repo.MAX_UNUSED_CLIENTS", 5)
    connected, deciding = await App(harness).connect(user), App(harness)
    request = await deciding.ask(user)
    honest = [from_network(harness, address) for address in ("203.0.113.1", "2001:db8:a::1")]
    for app in honest:
        await app.register()
    flood = [from_network(harness, address) for n in range(4) for address in (
        f"198.51.100.{n}", f"2001:db8:bad:{n}::1", f"::ffff:192.0.2.{n}")]
    for app in flood:
        assert (await app.register()).status_code == 201
    assert [await registered(harness, app) for app in (connected, deciding, *honest)] == [True] * 4
    kept = [app for app in flood if await registered(harness, app)]
    assert len(kept) == 3 and kept == flood[-3:]            # the oldest of the network with the most
    answer = await user.post(f"/api/ai/requests/{request}/approve", json={})
    assert (await deciding.redeem(query(answer.json()["redirect_to"])["code"])).status_code == 200
    assert (await connected.refresh()).status_code == 200


async def test_one_network_has_a_share_of_the_registrations(harness, user, monkeypatch):
    monkeypatch.setattr("second_attempt.storage.repo.MAX_PER_NETWORK", 3)
    apps = [from_network(harness, f"2001:db8:bad:{n}::1") for n in range(6)]
    connected, *others = apps
    await connected.connect(user)
    for app in others:
        assert (await app.register()).status_code == 201
    assert [await registered(harness, app) for app in apps] == [True, False, False, True, True, True]
    for app in others[2:]:
        await app.ask(user)
    late = from_network(harness, "2001:db8:bad:ffff::1")
    refused = await late.register()                         # nothing left that could go
    assert refused.status_code == 400 and "Try again in ten minutes" in refused.json()["error_description"]
    assert [await registered(harness, app) for app in others[2:]] == [True] * 3
    assert (await from_network(harness, "2001:db8:c::1").register()).status_code == 201
    await change(harness, update(AiRequestRow).values(expires_at=datetime.now(UTC)))
    assert (await late.register()).status_code == 201       # nobody decides on those any more


async def test_a_flood_from_many_networks_pushes_out_the_oldest(harness, monkeypatch):
    monkeypatch.setattr("second_attempt.storage.repo.MAX_UNUSED_CLIENTS", 3)
    apps = [from_network(harness, f"2001:db8:{n:x}::1") for n in range(9, 0, -1)]
    for app in apps:
        await app.register()
    assert [await registered(harness, app) for app in apps] == [False] * 6 + [True] * 3
    async with harness.services.sessions() as db:
        kept = (await db.scalars(select(AiClientRow.network))).all()
    assert len(set(kept)) == 3 and not any("2001" in network for network in kept)       # a hash, not an address


async def test_a_connected_app_does_not_tell_where_it_was_registered(harness, user):
    app = App(harness)
    await app.register()
    async with harness.services.sessions() as db:
        assert await db.scalar(select(AiClientRow.network))
    await app.connect(user)
    async with harness.services.sessions() as db:
        assert await db.scalar(select(AiClientRow.network)) == ""


async def test_a_stranger_cannot_use_up_the_registrations_of_claude(harness, user):
    """All users of Claude register from the same few addresses."""
    quotas = harness.services.address_quotas
    quotas["/register"].limit = 2
    codes = [(await App(harness, "https://coach.example/cb").register()).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
    for known in (CLAUDE, CHATGPT):
        assert (await App(harness, known).register()).status_code == 201
    assert (await App(harness).register(redirect_uris=[CLAUDE, "https://coach.example/cb"])).status_code == 429
    for broken in (b"", b"[" * 60_000, b'{"redirect_uris": 1}', b'{"redirect_uris": [1]}', b"[]"):
        assert (await user.post("/register", content=broken)).status_code == 429
    quotas["/register"].limit, quotas[KNOWN_REGISTER].limit = 200, 2
    assert (await App(harness).register()).status_code == 429       # theirs is higher, not missing
    assert (await user.post("/register", content=b"[" * 60_000)).status_code == 400


async def test_a_disconnected_app_can_ask_again_with_its_old_registration(harness, user):
    app = await App(harness).connect(user)
    await change(harness, update(AiClientRow).values(created_at=datetime.now(UTC) - timedelta(days=30)))
    await user.delete(f"/api/ai/connections/{(await app.who())['connection_id']}")
    await purge(harness)
    await app.connect(user)
    assert (await app.call()).status_code == 200


async def test_registrations_follow_a_key_rotation(tmp_path):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    async with running(make_settings(tmp_path, token_key=old)) as harness:
        app = App(harness)
        await app.register(token_endpoint_auth_method="client_secret_post")
        info = app.info
    for keys, status in ((f"{new},{old}", 400), (new, 400), (Fernet.generate_key().decode(), 401)):
        async with running(make_settings(tmp_path, token_key=keys)) as harness:
            app = App(harness)
            app.info = info
            assert (await app.refresh("x")).status_code == status       # 400: known app, unknown token


async def test_form_encoding_is_what_the_token_endpoint_reads(harness, user):
    app = App(harness)
    code = await app.allowed(user)
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": CLAUDE, "code_verifier": app.verifier,
            "client_id": app.info["client_id"]}
    assert (await app.http.post("/token", json=form)).status_code == 401
    good = await app.http.post("/token", content=urlencode(form),
                               headers={"content-type": "application/x-www-form-urlencoded"})
    assert good.status_code == 200 and good.json()["scope"] == "film"
