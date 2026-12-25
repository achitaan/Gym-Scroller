"""What a stranger, or one free demo account, can and cannot make this server do."""
import asyncio
import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
import uvicorn
from starlette.requests import HTTPConnection
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from second_attempt.routes import training
from second_attempt.routes.analyses import UPLOAD_PREFIX, delete_abandoned_uploads
from second_attempt.security import JSON_BODY_LIMIT, BodyLimit, Quota, client_address

from ..platform.conftest import make_settings, running

FORWARDED = "x-forwarded-for"


def connection(peer: str, *forwarded: str) -> HTTPConnection:
    return HTTPConnection({"type": "http", "client": (peer, 1), "headers": [
        (FORWARDED.encode(), value.encode()) for value in forwarded]})


def test_client_address_ignores_what_the_client_sent():
    assert client_address(connection("6.6.6.6", "6.6.6.6, 198.51.100.7"), 1) == "198.51.100.7"
    assert client_address(connection("6.6.6.6", "6.6.6.6", "198.51.100.7, 10.0.0.1"), 2) == "198.51.100.7"
    assert client_address(connection("198.51.100.7", "6.6.6.6"), 0) == "198.51.100.7"
    assert client_address(connection("198.51.100.7"), 1) == "198.51.100.7"
    one, two = (client_address(connection("x", f"2001:db8:1:2::{end}"), 1) for end in ("1", "ffff"))
    assert one == two != client_address(connection("x", "2001:db8:1:3::1"), 1)
    mapped = [client_address(connection(f"::ffff:198.51.100.{n}"), 0) for n in (7, 8)]      # listening on both kinds
    assert mapped == ["198.51.100.7", "198.51.100.8"]


@pytest.mark.parametrize(("proxies", "sent", "address"), [
    ("0", ["203.0.113.9"], "198.51.100.7"),                     # a made-up header, straight from the client
    ("1", ["203.0.113.9, 192.0.2.4"], "192.0.2.4"), (None, ["203.0.113.9, 192.0.2.4"], "192.0.2.4"),
    ("2", ["203.0.113.9, 192.0.2.4", "10.0.0.1"], "192.0.2.4"), ("1", [], "198.51.100.7")])
def test_the_image_takes_the_address_from_whoever_can_be_trusted(tmp_path, proxies, sent, address):
    """Runs the start command of the image with programs that only say how they were called."""
    script = json.loads((Path(__file__).parents[3] / "Dockerfile").read_text().rpartition("CMD ")[2])[2]
    for program in ("python", "alembic", "uvicorn"):
        (tmp_path / program).write_text('#!/bin/sh\n[ "${0##*/}" != uvicorn ] || printf "%s\\n" "$@"\n')
        (tmp_path / program).chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "PORT": "8000", **({"SA_TRUSTED_PROXIES": proxies} if proxies else {})}
    started = subprocess.run(["/bin/sh", "-c", script], env=env, capture_output=True, text=True, check=True)
    flags = uvicorn.main.make_context("uvicorn", started.stdout.splitlines()).params
    assert flags["app"] == "second_attempt.main:app" and flags["port"] == 8000
    seen = []

    async def app(scope, receive, send):
        seen.append(client_address(HTTPConnection(scope), int(proxies or 1)))
    if flags["proxy_headers"]:
        app = ProxyHeadersMiddleware(app, flags["forwarded_allow_ips"])
    asyncio.run(app(connection("198.51.100.7", *sent).scope, None, None))
    assert seen == [address]


async def test_a_body_may_be_slow_but_not_endless(harness, monkeypatch):
    monkeypatch.setattr("second_attempt.security.BODY_GRACE_S", 0.2)
    monkeypatch.setattr("second_attempt.security.BODY_MIN_SPEED", 1000)

    async def body(size: int, pause: float = 0.05):
        for _ in range(10):
            yield b" " * size
            await asyncio.sleep(pause)
    browser = harness.browser()
    phone = await browser.post("/api/meet/plan", content=body(100))
    assert phone.status_code != 408                                     # half a second, but at a useful speed
    trickle = await browser.post("/api/meet/plan", content=body(1))
    assert trickle.status_code == 408 and trickle.headers["connection"] == "close"
    monkeypatch.setattr("second_attempt.security.BODY_PAUSE_S", 0.1)
    assert (await browser.post("/api/meet/plan", content=body(1000, pause=0.3))).status_code == 408


async def test_waiting_for_the_client_to_leave_is_not_a_slow_body(monkeypatch):
    monkeypatch.setattr("second_attempt.security.BODY_PAUSE_S", 0.05)
    left = [{"type": "http.request", "body": b"x", "more_body": False}]
    got = []

    async def receive():
        if left:
            return left.pop()
        await asyncio.sleep(0.2)
        return {"type": "http.disconnect"}

    async def app(scope, receive, send):
        got.extend([await receive(), await receive()])
    await BodyLimit(app, 200, None)({"type": "http", "method": "POST", "path": "/x", "headers": []}, receive, None)
    assert got[1] == {"type": "http.disconnect"}


async def test_spoofed_addresses_share_one_demo_quota(harness):
    harness.services.demo_quota.limit = 2
    answers = [await harness.browser().post("/api/auth/demo", headers={FORWARDED: f"203.0.113.{n}, 198.51.100.7"})
               for n in range(3)]
    assert [a.status_code for a in answers] == [200, 200, 429]


def test_quota_memory_is_bounded_and_the_window_slides(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("second_attempt.security.time.monotonic", lambda: now[0])
    monkeypatch.setattr(Quota, "MAX_KEYS", 3)
    quota = Quota(1, 60)
    assert quota.allow("a") and not quota.allow("a")
    now[0] = 60
    assert quota.allow("a")
    assert all(quota.allow(key) for key in "bcdefg") and len(quota._hits) == 3


@pytest.mark.parametrize("path", ["/api/analyses", "/api/analyses/upload"])
async def test_large_bodies_are_not_read_before_sign_in(harness, path):
    read = 0

    async def body():
        nonlocal read
        for _ in range(20):
            read += JSON_BODY_LIMIT
            yield b" " * JSON_BODY_LIMIT
    stranger = harness.browser()
    refused = await stranger.post(path, content=body())
    assert refused.status_code == 401 and refused.json()["code"] == "not_signed_in" and read == 0
    await stranger.demo()
    del stranger.headers["X-CSRF-Token"]
    refused = await stranger.post(path, content=body())
    assert refused.status_code == 403 and refused.json()["code"] == "csrf" and read == 0


async def test_host_header_does_not_skip_the_csrf_check(harness):
    browser = harness.browser()
    await browser.demo()
    del browser.headers["X-CSRF-Token"]
    refused = await browser.post("/api/auth/disconnect", headers={"host": "test/api/analyses?"})
    assert refused.status_code == 403 and (await harness.row_counts())["users"] == 1


async def test_one_user_cannot_run_everything_at_once(harness, monkeypatch):
    running_now, peak = 0, 0

    async def slow(*_):
        nonlocal running_now, peak
        running_now += 1
        peak = max(peak, running_now)
        await asyncio.sleep(0.02)
        running_now -= 1
        return {}
    monkeypatch.setattr(training, "progress_by_lift", slow)
    greedy, other = harness.browser(), harness.browser()
    await greedy.demo()
    await other.demo()
    answers = await asyncio.gather(*(greedy.get("/api/progress") for _ in range(12)))
    assert {a.status_code for a in answers} == {200} and peak == 3
    peak = 0
    await asyncio.gather(*(b.get("/api/progress") for b in (greedy, other) for _ in range(6)))
    assert peak == 6


async def test_expensive_requests_have_a_quota_per_user(harness):
    harness.services.user_quotas["POST /api/meet/plan"].limit = 2
    greedy, other = harness.browser(), harness.browser()
    await greedy.demo()
    await other.demo()
    codes = [(await greedy.post("/api/meet/plan", json={"simulations": 1000})).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert (await greedy.get("/api/workouts")).status_code == 200
    assert (await other.post("/api/meet/plan", json={"simulations": 1000})).status_code == 200


async def test_crash_answers_with_headers_and_logs_no_user_data(harness, monkeypatch, caplog):
    async def crash(*_):
        try:
            raise ValueError("etavirp"[::-1])        # the traceback quotes this line, not its result
        except ValueError as error:
            raise KeyError("etavirp"[::-1]) from error
    monkeypatch.setattr(training, "progress_by_lift", crash)
    browser = harness.browser()
    await browser.demo()
    with caplog.at_level(logging.DEBUG):
        response = await browser.get("/api/progress")
    assert response.status_code == 500 and set(response.json()) == {"code", "message"}
    assert response.headers["x-content-type-options"] == "nosniff" and response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "KeyError" in caplog.text and "ValueError" in caplog.text and "in crash" in caplog.text
    assert "private" not in caplog.text and "private" not in response.text


@pytest.mark.parametrize("body", [b"[" * 500_000, b'{"a":' * 100_000, b'{"increment_kg":' + b"9" * 6000 + b"}"])
async def test_hostile_json_is_refused(harness, body):
    browser = harness.browser()
    await browser.demo()
    response = await browser.post("/api/meet/plan", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 400


async def test_two_demo_users_cannot_reach_each_other(harness):
    alice, bob = harness.browser(), harness.browser()
    await alice.demo()
    await bob.demo()
    draft = (await alice.get("/api/experiments")).json()[0]
    test = (await alice.post("/api/experiments", json=draft)).json()["id"]
    routine = (await alice.get("/api/routines")).json()[0]["id"]
    change = {"routine_id": routine, "reason": "r", "experiment_id": test, "changes": [
        {"kind": "remove_set", "exercise_index": 0, "set_index": 0, "rationale": "x"}]}
    proposal = (await alice.post("/api/proposals", json=change)).json()["id"]
    for path in (f"experiments/{test}/start", f"experiments/{test}/abandon", f"experiments/{test}/conclude",
                 f"proposals/{proposal}/apply", f"proposals/{proposal}/reject"):
        assert (await bob.post(f"/api/{path}")).status_code == 404
    assert (await bob.post("/api/proposals", json=change)).status_code == 404
    assert (await alice.post(f"/api/proposals/{proposal}/reject")).status_code == 200


async def test_every_state_changing_route_needs_the_csrf_header(harness):
    browser = harness.browser()
    await browser.demo()
    del browser.headers["X-CSRF-Token"]
    open_routes = {"/api/auth/demo", "/api/hevy/webhook"}       # own-site check, signature
    schema = (await browser.get("/api/openapi.json")).json()["paths"]
    changing = [(method, path) for path, methods in schema.items() for method in methods if method != "get"]
    assert len(changing) > 10
    for method, path in changing:
        if path not in open_routes:
            assert (await browser.request(method, path)).json()["code"] == "csrf", path
    assert (await harness.row_counts())["users"] == 1


async def test_sign_in_routes_refuse_other_sites(tmp_path):
    settings = make_settings(tmp_path, public_url="https://app.example", session_secret="s" * 40,
                             token_key="MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
    async with running(settings) as harness:
        browser = harness.browser()
        for headers in ({"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"},
                        {"origin": "https://evil.example"}):
            assert (await browser.post("/api/auth/demo", headers=headers)).status_code == 403
            started = await browser.get("/api/auth/hevy/start?measurements=1", headers=headers)
            assert started.headers["location"] == "/" and "set-cookie" not in started.headers
        started = await browser.get("/api/auth/hevy/start", headers={"sec-fetch-site": "same-origin"})
        opened = await browser.post("/api/auth/demo", headers={"origin": "https://app.example"})
        for response, name in ((started, "__Host-sa_oauth_state="), (opened, "__Host-sa_session=")):
            cookie = response.headers["set-cookie"]
            assert cookie.startswith(name) and "Domain" not in cookie
            assert {"Secure", "HttpOnly", "Path=/", "SameSite=lax"} <= set(cookie.split("; "))


async def test_out_of_range_dates_are_refused(harness):
    browser = harness.browser()
    await browser.demo()
    answer = await browser.get("/api/workouts?before=0001-01-01T00:00:00%2B14:00")
    assert answer.status_code == 422


def test_start_deletes_only_abandoned_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old, active = tmp_path / f"{UPLOAD_PREFIX}old.mp4", tmp_path / f"{UPLOAD_PREFIX}new.mp4"
    other = tmp_path / "other.mp4"
    for path in (old, active, other):
        path.write_bytes(b"video")
    for path in (old, other):
        os.utime(path, (0, 0))
    delete_abandoned_uploads()
    assert not old.exists() and active.exists() and other.exists()
