import copy

import pytest
from sqlalchemy import select

from second_attempt.contracts import AppliedEdit, RoutineChange
from second_attempt.hevy import normalise
from second_attempt.routes import experiments
from second_attempt.routes.proposals import TWICE
from second_attempt.storage import Repo
from second_attempt.storage.models import User

from ..fake_hevy import data, schema
from .test_account import experiment

NEW_SET = {"weight_kg": 107.5, "reps": 3}


async def connected(harness):
    harness.hevy.routines["u1"] = [data.routine()]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1")
    await browser.post("/api/sync")
    harness.hevy.requests.clear()
    return browser


async def propose(browser, *changes):
    response = await browser.post("/api/proposals", json={
        "routine_id": "r1", "reason": "test", "changes": [{"rationale": "x", **c} for c in changes]})
    assert response.status_code == 200, response.text
    return response.json()


async def test_nothing_is_written_until_apply(harness):
    browser = await connected(harness)
    proposal = await propose(browser, {"kind": "remove_set", "exercise_index": 0, "set_index": 2})
    assert proposal["status"] == "pending" and len(proposal["after"]["exercises"][0]["sets"]) == 2
    assert all(r.method == "GET" for r in harness.hevy.requests)
    assert (await browser.post(f"/api/proposals/{proposal['id']}/reject")).json()["status"] == "rejected"
    assert (await browser.post(f"/api/proposals/{proposal['id']}/apply")).status_code == 409
    assert harness.hevy.puts == []


async def test_untouched_content_round_trips_losslessly(harness):
    browser = await connected(harness)
    before = copy.deepcopy(harness.hevy.routines["u1"][0])["exercises"]
    proposal = await propose(
        browser,
        {"kind": "add_exercise", "template_id": "PAUSE", "exercise_index": 1, "sets": [NEW_SET, NEW_SET],
         "note": "Slow"},
        {"kind": "set_note", "exercise_index": 0, "note": "Test week 1"},
        {"kind": "update_set", "exercise_index": 0, "set_index": 2, "set": {"weight_kg": 117.5, "reps": 5}},
        {"kind": "add_set", "exercise_index": 0, "set_index": 1,
         "set": {"type": "warmup", "weight_kg": 100, "reps": 2}},
        {"kind": "set_note", "exercise_index": 3, "note": "Second note"})
    applied = await browser.post(f"/api/proposals/{proposal['id']}/apply")
    assert applied.status_code == 200, applied.text
    [body] = harness.hevy.puts
    sent = body["routine"]
    assert (sent["title"], sent["folder_id"]) == ("Squat day", 42) and "notes" not in sent
    squat, pause, stairs, plank = sent["exercises"]

    def fields(raw_set):
        return {k: v for k, v in raw_set.items() if k != "index"}
    assert squat["sets"][0] == fields(before[0]["sets"][0])
    assert squat["sets"][1]["weight_kg"] == 100 and squat["sets"][1]["type"] == "warmup"
    assert squat["sets"][2] == fields(before[0]["sets"][1])         # 142.88 kg and its 3 to 5 rep range survive
    assert squat["sets"][3]["weight_kg"] == 117.5
    assert squat["pinned_notes"] == [{"content": "Stay tight"}, {"content": "Film it"}, {"content": "Test week 1"}]
    assert "notes" not in squat and squat["rest_seconds"] == 180
    assert pause["exercise_template_id"] == "PAUSE" and len(pause["sets"]) == 2
    assert pause["pinned_notes"] == [{"content": "Slow"}]
    assert stairs["sets"] == [fields(before[1]["sets"][0])] and stairs["superset_id"] == 1
    assert stairs["pinned_notes"] == [] and stairs["sets"][0]["custom_metric"] == 55
    assert plank["sets"] == [fields(before[2]["sets"][0])] and plank["superset_id"] == 1
    assert plank["pinned_notes"] == [{"content": "Breathe"}, {"content": "Second note"}] and "notes" not in plank
    body = applied.json()
    assert body["status"] == "applied"
    assert body["after"]["exercises"] == proposal["after"]["exercises"]     # what was approved is what Hevy now has
    assert (await browser.get("/api/routines")).json()[0]["exercises"] == body["after"]["exercises"]
    methods = [r.method for r in harness.hevy.requests if r.path == "/v1/routines/r1"]
    assert methods == ["GET", "GET", "PUT", "GET"]
    assert (await browser.post(f"/api/proposals/{proposal['id']}/apply")).status_code == 409
    assert len(harness.hevy.puts) == 1


def test_payloads_without_pinned_notes_keep_the_deprecated_note():
    """Hevy documents both note fields. If only the old one comes back, the note must still survive an edit."""
    raw = data.routine()
    for exercise in raw["exercises"]:
        del exercise["pinned_notes"]
    changes = [RoutineChange(kind="set_note", exercise_index=0, note="New", rationale="x")]
    body = normalise.routine_put_body(raw, normalise.edit(normalise.routine(raw), changes), changes)
    squat, _, plank = body["routine"]["exercises"]
    assert squat["pinned_notes"] == [{"content": "Stay tight\nFilm it"}, {"content": "New"}] and "notes" not in squat
    assert plank["notes"] == "Breathe" and "pinned_notes" not in plank
    assert schema.body_problems("PUT", "/v1/routines/r1", body) == []


def test_unknown_and_missing_fields_are_tolerated():
    raw = {**data.simple_workout("w"), "is_private": False}
    raw["exercises"][0]["sets"] = [{"type": "myo", "reps": 3, "brand_new": 1}, {}]
    first, second = normalise.workout(raw).exercises[0].sets
    assert (first.type, first.reps, second.reps) == ("normal", 3, None)
    assert normalise.workout({"title": "no id"}) is None and normalise.routine({}) is None


@pytest.mark.parametrize("edit", ["content", "timestamp"])
async def test_stale_routine_is_never_overwritten(harness, edit):
    browser = await connected(harness)
    proposal = await propose(browser, {"kind": "remove_set", "exercise_index": 0, "set_index": 2})
    routine = harness.hevy.routines["u1"][0]
    if edit == "content":
        routine["exercises"][1]["sets"][0]["custom_metric"] = 60
    else:
        routine["updated_at"] = "2026-12-01T10:00:01Z"
    for _ in range(2):
        response = await browser.post(f"/api/proposals/{proposal['id']}/apply")
        assert response.status_code == 409 and response.json()["code"] == "stale"
    assert harness.hevy.puts == []
    assert (await browser.get("/api/proposals")).json()[0]["status"] == "stale"


async def test_retry_after_a_lost_answer_does_not_write_twice(harness):
    browser = await connected(harness)
    proposal = await propose(browser, {"kind": "remove_set", "exercise_index": 0, "set_index": 2})
    routine = harness.hevy.routines["u1"][0]
    del routine["exercises"][0]["sets"][2]                          # the write arrived, the answer did not
    routine["updated_at"] = "2026-12-02T10:00:00Z"
    assert (await browser.post(f"/api/proposals/{proposal['id']}/apply")).json()["status"] == "applied"
    assert harness.hevy.puts == []


async def test_impossible_changes_are_refused(harness):
    browser = await connected(harness)
    for change in ({"kind": "remove_set", "exercise_index": 9, "set_index": 0},
                   {"kind": "add_exercise", "template_id": "UNKNOWN", "sets": [NEW_SET]}):
        body = {"routine_id": "r1", "reason": "x", "changes": [{"rationale": "x", **change}]}
        assert (await browser.post("/api/proposals", json=body)).status_code == 422


PAUSE = {"kind": "add_exercise", "template_id": "PAUSE", "exercise_index": 1, "sets": [NEW_SET], "rationale": "x"}


async def with_test(harness, *changes, routines=("r1",)):
    """A browser and the id of its test. Hevy has the routines."""
    browser = await connected(harness)
    harness.hevy.routines["u1"] = [data.routine(i) | {"title": f"Squat day {i}"} for i in routines]
    await browser.post("/api/sync")
    claimed = {"routine_id": "r1", "routine_title": "x", "exercises": {"PAUSE": 0, data.SQUAT: 0}}
    draft = experiment().model_dump(mode="json") | {"changes": changes or [PAUSE], "applied_to": [claimed]}
    test = (await browser.post("/api/experiments", json=draft)).json()
    assert test["applied_to"] == []             # only the server fills it in
    return browser, test


async def put(browser, test, routine_id="r1", changes=None):
    return await browser.post("/api/proposals", json={
        "routine_id": routine_id, "reason": "test", "changes": changes or test["changes"], "experiment_id": test["id"]})


async def applied_to(browser) -> list[tuple[str, str]]:
    [test] = (await browser.get("/api/experiments")).json()
    return [(a["routine_id"], a["routine_title"]) for a in test["applied_to"]]


async def test_a_test_goes_into_a_routine_once(harness):
    browser, test = await with_test(harness, routines=("r1", "r2", "r3"))
    # Three edits wait at the same time, as when the sheet is opened in two tabs.
    first, second, elsewhere = [(await put(browser, test, r)).json() for r in ("r1", "r1", "r2")]
    assert await applied_to(browser) == []
    assert (await browser.post(f"/api/proposals/{first['id']}/apply")).json()["status"] == "applied"
    assert await applied_to(browser) == [("r1", "Squat day r1")]
    for refused in [await browser.post(f"/api/proposals/{second['id']}/apply"), await put(browser, test)]:
        assert refused.status_code == 409
        assert refused.json() == {"code": "already_there", "message": "This change is already in Squat day r1."}
    assert len(harness.hevy.puts) == 1
    states = {p["id"]: p["status"] for p in (await browser.get("/api/proposals")).json()}
    assert states == {first["id"]: "applied", second["id"]: "stale", elsewhere["id"]: "pending"}
    assert (await browser.post(f"/api/proposals/{elsewhere['id']}/apply")).json()["status"] == "applied"
    assert await applied_to(browser) == [("r1", "Squat day r1"), ("r2", "Squat day r2")]
    # A routine with the exercise that did not get it from this test is not mistaken for one.
    harness.hevy.routines["u1"][2]["exercises"].append(harness.hevy.routines["u1"][0]["exercises"][1] | {"index": 3})
    third = await put(browser, test, "r3")
    assert third.status_code == 200 and third.json()["cautions"] == [TWICE]
    # What the user does with the test does not lose it.
    for step in ("start", "abandon"):
        assert len((await browser.post(f"/api/experiments/{test['id']}/{step}")).json()["applied_to"]) == 2


async def test_a_change_the_user_took_out_can_be_put_back(harness):
    browser, test = await with_test(harness)
    first = (await put(browser, test)).json()
    await browser.post(f"/api/proposals/{first['id']}/apply")
    harness.hevy.routines["u1"][0]["exercises"].pop(1)
    harness.hevy.routines["u1"][0]["title"] = "Leg day"
    again = await put(browser, test)            # read fresh, before any sync
    assert again.status_code == 200 and again.json()["cautions"] == []
    assert await applied_to(browser) == []
    assert (await browser.post(f"/api/proposals/{again.json()['id']}/apply")).json()["status"] == "applied"
    assert await applied_to(browser) == [("r1", "Leg day")]
    assert (await put(browser, test)).json()["message"] == "This change is already in Leg day."
    harness.hevy.routines["u1"].clear()
    await browser.post("/api/sync")
    assert await applied_to(browser) == []      # the routine is gone


async def test_a_second_place_for_an_exercise_is_counted(harness):
    """A test may add lighter squats to a squat day. Those are not there because squats are."""
    browser, test = await with_test(harness, PAUSE | {"template_id": data.SQUAT})
    first = (await put(browser, test)).json()
    assert first["cautions"] == [TWICE]
    await browser.post(f"/api/proposals/{first['id']}/apply")
    assert len(await applied_to(browser)) == 1
    assert (await put(browser, test)).json()["code"] == "already_there"
    harness.hevy.routines["u1"][0]["exercises"].pop(1)
    assert (await put(browser, test)).status_code == 200 and await applied_to(browser) == []


async def test_an_edit_that_adds_an_exercise_twice_says_so(harness):
    browser, test = await with_test(harness)
    other = {"kind": "remove_set", "exercise_index": 0, "set_index": 2, "rationale": "x"}
    assert (await propose(browser, PAUSE))["cautions"] == []
    assert (await propose(browser, PAUSE, PAUSE))["cautions"] == [TWICE]
    by_hand = await propose(browser, PAUSE)     # names no test
    await browser.post(f"/api/proposals/{by_hand['id']}/apply")
    assert await applied_to(browser) == []
    assert (await put(browser, test)).json()["cautions"] == [TWICE]         # allowed: the user sees it and decides
    assert (await put(browser, test, changes=[other])).json()["cautions"] == []


async def test_a_lost_answer_still_counts_as_applied(harness):
    browser, test = await with_test(harness)
    first = (await put(browser, test)).json()
    await browser.post(f"/api/proposals/{first['id']}/apply")
    added = harness.hevy.routines["u1"][0]["exercises"].pop(1)
    second = (await put(browser, test)).json()
    harness.hevy.routines["u1"][0]["exercises"].insert(1, added)        # the write arrived, the answer did not
    harness.hevy.routines["u1"][0]["updated_at"] = "2026-12-02T10:00:00Z"
    done = await browser.post(f"/api/proposals/{second['id']}/apply")
    assert done.status_code == 200, done.text
    assert len(harness.hevy.puts) == 1 and len(await applied_to(browser)) == 1


async def test_counting_sessions_does_not_undo_an_apply(harness, monkeypatch):
    """Reading the tests stores the sessions it counted. An Apply that came in between is newer than what it read."""
    browser, test = await with_test(harness)
    monkeypatch.setattr(experiments.experiments, "observe", lambda e, *_: e.model_copy(update={"takes": "Counted."}))
    await browser.post(f"/api/experiments/{test['id']}/start")
    async with harness.services.sessions() as db:
        repo = Repo(db, (await db.scalars(select(User.id))).one())
        read = (await repo.experiment(test["id"])).model_copy(update={"takes": None})
        newer = read.model_copy(update={"applied_to": [
            AppliedEdit(routine_id="r1", routine_title="Squat day", exercises={"PAUSE": 1})]})
        await repo.save_experiment(newer)
        assert [e.takes for e in await experiments.refresh(repo, [read])] == ["Counted."]
        assert await repo.experiment(test["id"]) == newer
        await experiments.refresh(repo, [newer])
        assert (await repo.experiment(test["id"])).takes == "Counted."
