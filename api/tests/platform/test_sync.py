"""The first read, limits in the middle of it, and changes afterwards, against the fake Hevy."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from second_attempt.hevy import RateLimiter, sync

from ..fake_hevy import data


async def connected(harness, count: int, user: str = "u1"):
    harness.hevy.workouts[user] = data.history(count, datetime.now(UTC), f"{user}-")
    harness.hevy.routines[user] = [data.routine(f"{user}-r")]
    browser = harness.browser()
    await browser.connect(harness.hevy, user)
    return browser


async def stored(browser) -> list[str]:
    return [w["id"] for w in (await browser.get("/api/me/export")).json()["workouts"]]


def wait_out_the_limit(harness) -> None:
    harness.hevy.remaining = None
    fresh = RateLimiter()
    harness.services.client._limiter = harness.services.oauth._limiter = fresh


async def test_long_history_in_one_go(harness):
    browser = await connected(harness, 600)
    result = (await browser.post("/api/sync")).json()
    assert result["workouts"] == 600 and not result["partial"] and result["message"] is None
    assert await stored(browser) == [w["id"] for w in harness.hevy.workouts["u1"]]
    sizes = {r.query.get("pageSize") for r in harness.hevy.requests if r.path == "/v1/workouts"}
    assert sizes == {"10"} and all(r.status == 200 for r in harness.hevy.requests if r.path.startswith("/v1/"))


async def test_limit_in_the_middle_keeps_the_newest_and_continues_later(harness):
    browser = await connected(harness, 600)
    harness.hevy.remaining = 30
    first = (await browser.post("/api/sync")).json()
    everything = [w["id"] for w in harness.hevy.workouts["u1"]]
    kept = first["workouts"]
    assert 0 < kept < 300 and first["partial"] and "Hevy is limiting requests" in first["message"]
    assert await stored(browser) == everything[:kept]
    assert (await browser.get("/api/progress")).json()[0]["points"]      # useful before the rest arrives

    # While waiting: a new workout, a deleted one, and an edit of one that has not been read yet.
    harness.hevy.save_workout("u1", data.simple_workout("brand-new", day=1) | {
        "start_time": datetime.now(UTC).isoformat()})
    harness.hevy.delete_workout("u1", everything[3])
    old = harness.hevy.workouts["u1"][-1]
    harness.hevy.save_workout("u1", {**old, "title": "Edited"})
    wait_out_the_limit(harness)
    harness.hevy.requests.clear()
    second = (await browser.post("/api/sync")).json()
    assert second["workouts"] == 600 and not second["partial"] and second["message"] is None
    assert await stored(browser) == [w["id"] for w in harness.hevy.workouts["u1"]]
    pages = sorted(int(r.query["page"]) for r in harness.hevy.requests if r.path == "/v1/workouts")
    assert pages[0] >= kept // 10 - 1                                   # it continued, it did not start over


async def test_more_than_one_sync_can_hold(harness, monkeypatch):
    monkeypatch.setattr(sync, "HISTORY_PAGES", 7)
    browser = await connected(harness, 155)
    counts = []
    for _ in range(3):
        result = (await browser.post("/api/sync")).json()
        counts.append((result["workouts"], result["partial"]))
    assert counts == [(70, True), (130, True), (155, False)]
    assert await stored(browser) == [w["id"] for w in harness.hevy.workouts["u1"]]


async def test_outage_before_anything_was_read_is_an_error(harness):
    browser = await connected(harness, 60)
    harness.hevy.fail_with["/v1/workouts"] = 503
    response = await browser.post("/api/sync")
    assert response.status_code == 502 and response.json()["code"] == "hevy_unavailable"
    harness.hevy.fail_with.clear()
    assert (await browser.post("/api/sync")).json()["workouts"] == 60


async def test_a_flood_of_changes_reads_everything_again(harness, monkeypatch):
    monkeypatch.setattr(sync, "EVENT_PAGES", 2)
    browser = await connected(harness, 40)
    await browser.post("/api/sync")
    for raw in list(harness.hevy.workouts["u1"][:30]):
        harness.hevy.save_workout("u1", {**raw, "title": "Renamed"})
    harness.hevy.delete_workout("u1", harness.hevy.workouts["u1"][-1]["id"])
    assert (await browser.post("/api/sync")).json()["workouts"] == 39
    assert await stored(browser) == [w["id"] for w in harness.hevy.workouts["u1"]]


async def test_a_new_exercise_is_looked_up(harness, monkeypatch):
    browser = await connected(harness, 3)
    await browser.post("/api/sync")
    monkeypatch.setitem(data.TITLES, "NEW", "Back Squat (Barbell)")
    start = datetime.now(UTC) - timedelta(minutes=5)
    harness.hevy.save_workout("u1", data.workout("w-new", start, [("NEW", [data.workout_set(0, 180, 1, rpe=10)])]))
    await browser.post("/api/sync")
    lifts = {t["id"]: t["lift"] for t in (await browser.get("/api/templates")).json()}
    assert lifts["NEW"] == "squat"


async def test_two_requests_at_the_moment_the_token_expires(harness):
    browser = await connected(harness, 30)
    await browser.post("/api/sync")
    harness.hevy.expire_access_tokens()
    harness.hevy.requests.clear()
    answers = await asyncio.gather(
        browser.post("/api/sync"), browser.get(f"/api/exercise-history/{data.SQUAT}"),
        browser.get(f"/api/exercise-history/{data.BENCH}"))
    assert [a.status_code for a in answers] == [200, 200, 200]
    assert harness.hevy.paths().count("/api/token") == 1


async def test_exercise_history_reads_past_the_synced_part(harness, monkeypatch):
    monkeypatch.setattr(sync, "HISTORY_PAGES", 1)
    browser = await connected(harness, 60)
    await browser.post("/api/sync")
    points = (await browser.get(f"/api/exercise-history/{data.SQUAT}")).json()
    assert len(points) == 20 and points[-1]["e1rm"]["value"] == pytest.approx(405 * data.LB, abs=1e-3)


@pytest.mark.parametrize("secret", ["client-secret", "wrong"])
async def test_webhook(harness, secret):
    browser = await connected(harness, 30)
    await browser.post("/api/sync")
    harness.hevy.save_workout("u1", data.simple_workout("hooked") | {"start_time": datetime.now(UTC).isoformat()})
    body, headers = harness.hevy.webhook("u1", "hooked", secret)
    hevy = harness.browser()
    if secret == "wrong":
        assert (await hevy.post("/api/hevy/webhook", content=body, headers=headers)).status_code == 401
        assert len(await stored(browser)) == 30
        return
    altered = await hevy.post("/api/hevy/webhook", content=body + b" ", headers=headers)
    assert altered.status_code == 401
    for _ in range(2):                      # Hevy may deliver the same workout more than once
        assert (await hevy.post("/api/hevy/webhook", content=body, headers=headers)).status_code == 200
    assert (await stored(browser))[0] == "hooked" and len(await stored(browser)) == 31
    for unknown in (harness.hevy.webhook("nobody", "hooked"), harness.hevy.webhook("u1", "already-deleted")):
        assert (await hevy.post("/api/hevy/webhook", content=unknown[0], headers=unknown[1])).status_code == 200
    assert len(await stored(browser)) == 31


async def test_disconnect_during_the_first_read(harness):
    browser = await connected(harness, 600)
    harness.hevy.delay_s = 0.01
    halfway = asyncio.Event()
    harness.hevy.on_request = lambda _: harness.hevy.paths().count("/v1/workouts") > 20 and halfway.set()
    reading = asyncio.create_task(browser.post("/api/sync"))
    await halfway.wait()
    assert (await harness.row_counts())["workouts"]
    assert (await browser.post("/api/auth/disconnect")).status_code == 204
    assert (await reading).status_code == 401
    assert set((await harness.row_counts()).values()) == {0}
