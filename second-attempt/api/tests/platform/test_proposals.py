import copy

import pytest

from second_attempt.contracts import RoutineChange
from second_attempt.hevy import normalise

from ..fake_hevy import data, schema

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
