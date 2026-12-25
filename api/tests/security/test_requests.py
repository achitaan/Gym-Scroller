"""What a stranger, or one free demo account, can and cannot make this server do."""
import asyncio
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest
import uvicorn
from starlette.requests import HTTPConnection
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from second_attempt.errors import invalid
from second_attempt.routes import training
from second_attempt.routes.analyses import UPLOAD_PREFIX, delete_abandoned_uploads
from second_attempt.security import (
    BODY_MIN_SPEED,
    BODY_PATIENCE_S,
    READ_AT_ONCE,
    SESSION_COOKIE,
    SMALL_BODY_LIMIT,
    BodyLimit,
    Quota,
    client_address,
)

from ..platform.conftest import Browser, Held, make_settings, running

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
    monkeypatch.setattr("second_attempt.security.BODY_PATIENCE_S", 0.2)
    monkeypatch.setattr("second_attempt.security.BODY_MIN_SPEED", 1000)

    async def body(*sizes: int, pause: float = 0.05):
        for size in sizes:
            yield b" " * size
            await asyncio.sleep(pause)
    browser = harness.browser()
    await browser.demo()
    for path in ("/api/meet/plan", "/api/analyses"):
        phone = await browser.post(path, content=body(*[100] * 10))
        assert phone.status_code == 422                             # half a second, but at a useful speed
        for trickle in (body(*[1] * 10), body(50_000, *[1] * 10), body(1000, 1000, pause=0.4)):
            refused = await browser.post(path, content=trickle)
            assert refused.status_code == 408 and refused.headers["connection"] == "close"
    minute = 3_000_000 / 50_000                                     # a slow phone and the longest set most people film
    assert BODY_MIN_SPEED * minute < 3_000_000 and BODY_PATIENCE_S < minute


async def test_waiting_for_the_client_to_leave_is_not_a_slow_body(monkeypatch):
    monkeypatch.setattr("second_attempt.security.BODY_PATIENCE_S", 0.05)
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
    stranger, body = harness.browser(), Endless()
    refused = await stranger.post(path, content=body)
    assert refused.status_code == 401 and refused.json()["code"] == "not_signed_in" and body.read == 0
    await stranger.demo()
    del stranger.headers["X-CSRF-Token"]
    refused = await stranger.post(path, content=body)
    assert refused.status_code == 403 and refused.json()["code"] == "csrf" and body.read == 0
    assert not harness.services.large_bodies and not harness.services.videos


class Endless(httpx.AsyncByteStream):
    read = 0

    async def __aiter__(self):
        while self.read < 20_000_000:
            self.read += 10_000
            yield b" " * 10_000


async def test_an_absurd_length_is_refused(harness):
    refused = await harness.browser().post("/api/auth/demo", content=b"{}", headers={"content-length": "0" * 5000})
    assert refused.status_code == 413


@pytest.mark.parametrize("path", ["/api/calls", "/api/hevy/webhook", "/api/auth/demo", "/api/nothing"])
async def test_a_stranger_sends_little(harness, path):
    stranger, body = harness.browser(), Endless()
    stranger.cookies.set(SESSION_COOKIE, "x" * 43)
    refused = await stranger.post(path, content=body, headers={"content-length": "990000"})
    assert refused.status_code == 401 and body.read == 0
    refused = await stranger.post(path, content=body)               # does not say how much is coming
    assert refused.status_code != 500 and body.read <= SMALL_BODY_LIMIT + 10_000
    small = await stranger.post(path, content=b" " * 60_000)
    assert small.status_code not in (408, 413, 500)


async def sending(harness, *people: Browser, size: int = 2_500_000) -> list[Held]:
    """Each has sent the start of a set, and the server waits for the rest."""
    room = harness.services.large_bodies
    before = set(room.uploads)
    held = [Held(person, "/api/analyses", b" " * size, {"content-length": str(size)}) for person in people]
    for _ in range(1000):
        if len(set(room.uploads) - before) == len(people) or all(one.answer.done() for one in held):
            break
        await asyncio.sleep(0.01)
    return held


async def test_one_user_sends_one_large_body_at_a_time(harness):
    greedy, other = harness.browser(), harness.browser()
    await greedy.demo()
    await other.demo()
    [first] = await sending(harness, greedy)
    assert harness.services.sessions.kw["bind"].pool.checkedout() == 0          # nobody waits for a database connection
    for path, size in (("/api/analyses", 2_500_000), ("/api/meet/plan", 990_000)):
        second = Endless()
        refused = await asyncio.wait_for(greedy.post(path, content=second, headers={"content-length": str(size)}), 5)
        assert refused.status_code == 429 and refused.json()["code"] == "still_sending" and second.read == 0
        assert refused.headers["retry-after"] == "5"
    assert (await greedy.post("/api/meet/plan", json={"simulations": 1000})).status_code == 200      # a small one
    assert (await other.post("/api/analyses", content=b" " * 70_000)).status_code == 422             # read, but no JSON
    assert (await first.finish()).status_code == 422
    assert (await greedy.post("/api/analyses", content=b" " * 70_000)).status_code == 422            # its place is free
    assert not harness.services.large_bodies


async def test_a_dead_upload_makes_room_for_the_next_try(harness, monkeypatch):
    """A phone that goes from Wi-Fi to mobile data leaves a connection behind that nobody closes."""
    monkeypatch.setattr("second_attempt.security.SILENT_S", 0.05)
    phone = harness.browser()
    await phone.demo()
    [dead] = await sending(harness, phone)
    await asyncio.sleep(0.1)
    [again] = await sending(harness, phone)
    assert (await asyncio.wait_for(dead.answer, 5)).status_code == 408
    assert (await again.finish()).status_code == 422
    assert not harness.services.large_bodies


async def test_a_lost_connection_gives_the_place_back(harness):
    async def gone():
        yield b" " * 1000
        raise ConnectionError
    phone = harness.browser()
    await phone.demo()
    await phone.post("/api/analyses", content=gone(), headers={"content-length": "2500000"})
    assert not harness.services.large_bodies
    [held] = await sending(harness, phone)
    assert len(harness.services.large_bodies) == 1
    held.answer.cancel()
    await asyncio.sleep(0.1)
    assert not harness.services.large_bodies


async def test_all_large_bodies_together_fit_into_memory(harness):
    """Twenty people send a set at the same time. More than that is told to come back, before anything is read."""
    people = [harness.browser() for _ in range(23)]
    for n, person in enumerate(people):
        await person.connect(harness.hevy, f"u{n}")
    held = await sending(harness, *people[:20])
    body = Endless()
    refused = await people[20].post("/api/analyses", content=body, headers={"content-length": "2500000"})
    assert refused.status_code == 503 and refused.json()["code"] == "busy" and body.read == 0
    refused = await people[21].post("/api/meet/plan", content=body, headers={"content-length": "70000"})
    assert refused.status_code == 503 and body.read == 0
    assert (await people[22].post("/api/analyses", content=body)).status_code == 503       # may be of any length
    assert {(await one.finish()).status_code for one in held} == {422}
    assert (await people[20].post("/api/analyses", content=b" " * 70_000)).status_code == 422


async def test_few_sets_are_read_at_the_same_time(harness, monkeypatch):
    now_read, most = 0, 0

    async def read(*_):
        nonlocal now_read, most
        now_read += 1
        most = max(most, now_read)
        await asyncio.sleep(0.3)
        now_read -= 1
        raise invalid("Read.")
    monkeypatch.setattr("second_attempt.routes.analyses.analyse_and_store", read)
    tracked = (Path(__file__).parents[2] / "second_attempt/demo/tracked_demo.json").read_bytes()
    people, body = [harness.browser() for _ in range(5)], b'{"tracked": ' + tracked + b"}"
    for person in people:
        await person.demo()
        person.headers["content-type"] = "application/json"

    async def all_send() -> set[str]:
        answers = await asyncio.gather(*(person.post("/api/analyses", content=body) for person in people))
        return {answer.json()["message"] for answer in answers}
    assert await all_send() == {"Read."} and most == READ_AT_ONCE
    assert await all_send() == {"Read."} and most == READ_AT_ONCE       # each gave its turn back
    monkeypatch.setattr("second_attempt.security.TURN_S", 0.01)
    assert await all_send() == {"Read."} and most > READ_AT_ONCE        # nobody waits for ever
    assert not harness.services.large_bodies


async def test_demo_accounts_cannot_fill_the_whole_room(harness):
    demos, member = [harness.browser() for _ in range(3)], harness.browser()
    for demo in demos:
        await demo.demo()
    await member.connect(harness.hevy, "u1")
    held = await sending(harness, *demos[:2], size=12_000_000)
    refused = await demos[2].post("/api/analyses", content=Endless(), headers={"content-length": "12000000"})
    assert refused.status_code == 503
    assert (await member.post("/api/analyses", content=b" " * 12_000_000)).status_code == 422
    assert {(await one.finish()).status_code for one in held} == {422}


async def test_slow_uploads_give_way_when_the_room_is_full(harness, monkeypatch):
    """Otherwise a few accounts that send as slowly as allowed keep everybody else out for as long as they like."""
    slow, member, late = [harness.browser() for _ in range(2)], harness.browser(), harness.browser()
    for demo in (*slow, late):
        await demo.demo()
    await member.connect(harness.hevy, "u1")
    held = []
    for person, size in ((slow[0], 12_000_000), (slow[1], 12_000_000), (member, 16_000_000)):       # in this order
        held += await sending(harness, person, size=size)
    size = {"content-length": "3000000"}
    assert (await late.post("/api/analyses", content=Endless(), headers=size)).status_code == 503       # still new
    monkeypatch.setattr("second_attempt.security.LONG_S", 0)
    assert (await late.post("/api/analyses", content=b" " * 3_000_000)).status_code == 422
    assert (await asyncio.wait_for(held[0].answer, 5)).status_code == 408                               # the oldest
    assert [(await one.finish()).status_code for one in held[1:]] == [422, 422]                         # nobody else
    assert not harness.services.large_bodies


def test_compose_publishes_the_app_on_this_machine_only():
    """Straight from outside there is no certificate, and anybody could make up the address that the limits go by."""
    compose = (Path(__file__).parents[3] / "compose.yaml").read_text()
    published = re.findall(r"ports: \[(.*)\]", compose)
    assert published == ['"127.0.0.1:8000:8000"'] and compose.count("ports:") == 1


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
