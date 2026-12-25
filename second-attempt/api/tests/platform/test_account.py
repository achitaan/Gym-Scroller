import hashlib
import hmac
import json

import httpx
import pytest

from second_attempt.contracts import Experiment, ExperimentArm, ExperimentStatus, FailurePattern, Lift
from second_attempt.errors import HevyRateLimited
from second_attempt.hevy.client import RateLimiter

from .conftest import make_settings
from .fake_hevy import CLIENT_SECRET, raw_routine, raw_workout


async def connected(harness, user="u1"):
    harness.hevy.workouts[user] = [raw_workout(f"{user}-w{i}", day=i) for i in range(28, 0, -1)]
    harness.hevy.routines[user] = [raw_routine(f"{user}-r")]
    browser = harness.browser()
    await browser.connect(harness.hevy, user)
    result = await browser.post("/api/sync")
    assert result.status_code == 200, result.text
    return browser, result.json()


def experiment() -> Experiment:
    return Experiment(
        id="client-id", lift=Lift.squat, question="q", hypothesis="h", pattern=FailurePattern.grind_sticking,
        metric="e1rm", metric_label="Estimated max", unit="kg", higher_is_better=True, minimum_effect=2.5,
        baseline=ExperimentArm(label="a", instruction="a"), intervention=ExperimentArm(label="b", instruction="b"),
        sessions_per_arm=6, status=ExperimentStatus.concluded, created_at="2020-01-01T00:00:00Z")


async def test_sync_pages_events_and_deletions(harness):
    browser, result = await connected(harness)
    assert (result["workouts"], result["templates"], result["routines"], result["partial"]) == (28, 2, 1, False)
    first = (await browser.get("/api/workouts?limit=2")).json()
    assert [w["id"] for w in first] == ["u1-w28", "u1-w27"]
    older = (await browser.get("/api/workouts", params={"limit": 1, "before": first[-1]["start_time"]})).json()
    assert [w["id"] for w in older] == ["u1-w26"]
    exercise = first[0]["exercises"][0]
    assert exercise["notes"] == "a\nb" and exercise["sets"][1]["type"] == "normal"
    templates = (await browser.get("/api/templates")).json()
    assert {t["id"]: t["lift"] for t in templates} == {"D04AC939": "squat", "PAUSE": None}
    history = (await browser.get("/api/exercise-history/D04AC939")).json()
    assert [(p["day"], p["weight_kg"], p["e1rm"]["value"]) for p in history] == [("2019-01-01", 100, 100)]

    harness.hevy.requests.clear()
    harness.hevy.events["u1"] = [
        {"type": "updated", "workout": raw_workout("u1-w28", day=28, weight=111)},
        {"type": "updated", "workout": raw_workout("u1-new", day=29)},
        {"type": "deleted", "id": "u1-w1", "deleted_at": "2026-12-01T00:00:00Z"}]
    assert (await browser.post("/api/sync")).json()["workouts"] == 28
    assert "/v1/workouts" not in harness.hevy.paths()
    since = next(r.url.params["since"] for r in harness.hevy.requests if r.url.path.endswith("/events"))
    assert since.endswith("Z")
    newest = (await browser.get("/api/workouts?limit=2")).json()
    assert newest[0]["id"] == "u1-new" and newest[1]["exercises"][0]["sets"][0]["weight_kg"] == 111


async def test_first_sync_is_capped_and_says_so(harness):
    harness.hevy.workouts["u1"] = [raw_workout(f"w{i}") for i in range(405)]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    result = (await browser.post("/api/sync")).json()
    assert result["workouts"] == 400 and result["partial"] and "400 most recent" in result["message"]


async def test_missing_scope_does_not_fail_the_sync(harness):
    harness.hevy.fail_with["/v1/routines"] = 403
    _, result = await connected(harness)
    assert result["workouts"] == 28 and result["partial"] and "routines" in result["message"]


async def test_users_cannot_reach_each_other(harness):
    alice, _ = await connected(harness, "alice")
    bob, _ = await connected(harness, "bob")
    draft = (await alice.post("/api/experiments", json=experiment().model_dump(mode="json"))).json()
    request = {"routine_id": "alice-r", "reason": "x",
               "changes": [{"kind": "remove_set", "exercise_index": 0, "set_index": 2, "rationale": "x"}]}
    proposal = (await alice.post("/api/proposals", json=request)).json()
    ids = {w["id"] for w in (await bob.get("/api/workouts?limit=100")).json()}
    assert ids and all(i.startswith("bob") for i in ids)
    assert (await bob.get("/api/experiments")).json() == [] and (await bob.get("/api/proposals")).json() == []
    for path in (f"experiments/{draft['id']}/start", f"proposals/{proposal['id']}/apply",
                 f"proposals/{proposal['id']}/reject"):
        assert (await bob.post(f"/api/{path}")).status_code == 404
    assert (await bob.post("/api/proposals", json=request)).status_code == 404
    assert "alice" not in (await bob.get("/api/me/export")).text
    assert harness.hevy.puts == []


async def test_csrf_and_sign_in_are_required(harness):
    browser, _ = await connected(harness)
    del browser.headers["X-CSRF-Token"]
    for method, path in (("POST", "sync"), ("POST", "auth/disconnect"), ("PATCH", "me"), ("DELETE", "analyses/x")):
        refused = await browser.request(method, f"/api/{path}", json={"units": "metric"})
        assert refused.status_code == 403 and refused.json()["code"] == "csrf"
    assert (await harness.browser().get("/api/workouts")).json()["code"] == "not_signed_in"
    foreign = await harness.browser().post("/api/auth/demo", headers={"sec-fetch-site": "cross-site"})
    assert foreign.status_code == 403


async def test_units_export_logout(harness):
    browser, _ = await connected(harness)
    assert (await browser.patch("/api/me", json={"units": "imperial"})).json()["units"] == "imperial"
    export = await browser.get("/api/me/export")
    assert "attachment" in export.headers["content-disposition"] and len(export.json()["workouts"]) == 28
    assert "access-" not in export.text and "refresh-" not in export.text
    old = browser.cookies["sa_session"]
    assert (await browser.post("/api/auth/logout")).status_code == 204
    replay = await harness.browser().get("/api/workouts", headers={"cookie": f"sa_session={old}"})
    assert replay.status_code == 401
    assert (await harness.row_counts())["workouts"] == 28


async def test_disconnect_deletes_every_row(harness):
    browser, _ = await connected(harness)
    await browser.demo()                    # signing into the demo must not remove the real account
    assert (await harness.row_counts())["users"] == 2
    await browser.connect(harness.hevy, "u1", measurements=1)
    counts = await harness.row_counts()
    assert counts["users"] == 1             # the demo lifter left with its session
    harness.hevy.weights["u1"] = [{"date": "2026-11-01", "weight_kg": 90.5}]
    await browser.post("/api/sync")
    await browser.post("/api/experiments", json=experiment().model_dump(mode="json"))
    await browser.post("/api/proposals", json={"routine_id": "u1-r", "reason": "x", "changes": [
        {"kind": "remove_set", "exercise_index": 0, "set_index": 2, "rationale": "x"}]})
    filled = {name for name, n in (await harness.row_counts()).items() if n}
    assert filled == set(counts) - {"analyses"}         # analyses are covered with the demo lifter
    assert (await browser.post("/api/auth/disconnect")).status_code == 204
    assert set((await harness.row_counts()).values()) == {0}


def signed(body: bytes, secret: str = CLIENT_SECRET) -> dict[str, str]:
    return {"hevy-signature": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


async def test_webhook(harness):
    browser, _ = await connected(harness)
    harness.hevy.workouts["u1"].append(raw_workout("hooked", day=30))
    body = json.dumps({"type": "workout.created", "workoutId": "hooked", "userId": "u1"}).encode()
    hevy = harness.browser()
    for headers in ({}, signed(body, "wrong"), signed(body + b" ")):
        assert (await hevy.post("/api/hevy/webhook", content=body, headers=headers)).status_code == 401
    assert (await harness.row_counts())["workouts"] == 28
    for _ in range(2):                      # Hevy may deliver the same workout more than once
        assert (await hevy.post("/api/hevy/webhook", content=body, headers=signed(body))).status_code == 200
    assert (await harness.row_counts())["workouts"] == 29
    assert (await browser.get("/api/workouts?limit=1")).json()[0]["id"] == "hooked"
    stranger = json.dumps({"type": "workout.created", "workoutId": "hooked", "userId": "nobody"}).encode()
    assert (await hevy.post("/api/hevy/webhook", content=stranger, headers=signed(stranger))).status_code == 200


async def test_hevy_limits_and_outages_are_reported(harness):
    browser, _ = await connected(harness)
    harness.hevy.fail_with["/v1/"] = 503
    assert (await browser.post("/api/sync")).json()["code"] == "hevy_unavailable"
    harness.hevy.fail_with["/v1/"] = 429
    assert (await browser.post("/api/sync")).json()["code"] == "hevy_rate_limited"
    harness.hevy.requests.clear()
    assert (await browser.post("/api/sync")).status_code == 503
    assert harness.hevy.requests == []      # cooling down: no further request leaves the process


async def test_failure_on_a_later_page_is_reported_and_stores_nothing(harness):
    harness.hevy.workouts["u1"] = [raw_workout(f"w{i}") for i in range(60)]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    harness.hevy.fail_pages = {4: 503}
    response = await browser.post("/api/sync")
    assert response.status_code == 502 and response.json()["code"] == "hevy_unavailable"
    assert (await harness.row_counts())["workouts"] == 0


async def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(limit=3, window_s=300, clock=lambda: now[0], max_wait_s=0)
    for _ in range(3):
        await limiter.acquire()
    with pytest.raises(HevyRateLimited):
        await limiter.acquire()
    now[0] = 300.0
    await limiter.acquire()


async def test_headers_limits_and_static_files(harness, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "a-1.js").write_text("1")
    (dist / "ort.wasm").write_bytes(b"\0asm")
    (tmp_path / "secret.txt").write_text("secret")
    browser = harness.browser()
    page = await browser.get("/experiments/123")
    assert page.text == "<html>app</html>" and page.headers["cache-control"] == "no-cache"
    assert page.headers["cross-origin-opener-policy"] == "same-origin"
    assert page.headers["cross-origin-embedder-policy"] == "credentialless"
    assert "'wasm-unsafe-eval'" in page.headers["content-security-policy"]
    assert "immutable" in (await browser.get("/assets/a-1.js")).headers["cache-control"]
    assert (await browser.get("/ort.wasm")).headers["content-type"] == "application/wasm"
    assert (await browser.get("/assets/gone.js")).status_code == 404
    assert (await browser.get(httpx.URL("http://test/%2e%2e/secret.txt"))).text != "secret"
    missing = await browser.get("/api/nope")
    assert missing.status_code == 404 and set(missing.json()) == {"code", "message"}
    assert (await browser.get("/api/healthz")).json() == {"status": "ok"}
    await browser.demo()
    large = await browser.post("/api/meet/plan", content=b" " * 1_100_000, headers={"content-type": "application/json"})
    assert large.status_code == 413

    async def chunks():
        for _ in range(12):
            yield b" " * 100_000
    assert (await browser.post("/api/meet/plan", content=chunks())).status_code == 413


@pytest.mark.parametrize("missing", ["token_key", "session_secret", "public_url", "database_url"])
def test_production_refuses_insecure_settings(tmp_path, missing):
    good = {"env": "production", "token_key": "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=",
            "session_secret": "s" * 40, "public_url": "https://example.com", "database_url": "postgres://u:p@h/db?sslmode=require"}
    settings = make_settings(tmp_path, **good)
    settings.check()
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db?ssl=require"
    bad = {"token_key": "", "session_secret": "short", "public_url": "http://x", "database_url": "sqlite+aiosqlite:///x"}
    with pytest.raises(RuntimeError):
        make_settings(tmp_path, **{**good, missing: bad[missing]}).check()


async def test_client_cannot_invent_experiment_results(harness):
    browser, _ = await connected(harness)
    draft = {**experiment().model_dump(mode="json"), "observations": [
        {"day": "2026-11-01", "arm": "baseline", "value": 999, "source_ref": "workout:someone-else"},
        {"day": "2026-11-02", "arm": "intervention", "value": 999, "source_ref": "workout:u1-w2"}]}
    saved = (await browser.post("/api/experiments", json=draft)).json()
    assert saved["id"] != "client-id" and saved["status"] == "proposed" and saved["observations"] == []
    started = (await browser.post(f"/api/experiments/{saved['id']}/start")).json()
    assert started["status"] == "running" and started["started_on"]
    assert (await browser.post(f"/api/experiments/{saved['id']}/start")).status_code == 409
    assert (await browser.post(f"/api/experiments/{saved['id']}/abandon")).json()["status"] == "abandoned"
    assert (await browser.post(f"/api/experiments/{saved['id']}/conclude")).status_code == 409
