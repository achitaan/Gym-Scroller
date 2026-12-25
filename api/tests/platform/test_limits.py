"""One request and one account can only store so much. Everything here was unlimited once, except the request body."""
import copy
import json

import pytest
from sqlalchemy import insert, select

from second_attempt.contracts import Experiment, SetAnalysis
from second_attempt.demo.seed import CLIP
from second_attempt.routes import limits
from second_attempt.storage.models import AnalysisRow, ExperimentRow, ProposalRow

BIG = "x" * 50_000
CHANGE = {"kind": "remove_set", "exercise_index": 0, "set_index": 0, "rationale": "x"}


@pytest.fixture
async def demo(harness):
    browser = harness.browser()
    await browser.demo()
    return browser


@pytest.fixture
async def draft(demo) -> dict:
    [film] = (await demo.get("/api/analyses")).json()
    return (await demo.post(f"/api/analyses/{film['id']}/experiment")).json()


async def copies(harness, table, count: int, **changes) -> None:
    async with harness.services.sessions() as db:
        row = await db.scalar(select(table).order_by(table.created_at.desc()))
        kept = {c.name: getattr(row, c.name) for c in table.__table__.columns}
        await db.execute(insert(table), [
            {**kept, "id": f"copy-{i}", "doc": {**row.doc, "id": f"copy-{i}", **changes}} for i in range(count)])
        await db.commit()


def strings(value, path=()):
    """Every place in a document that holds a text."""
    if isinstance(value, str):
        yield path
    inside = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, inner in inside:
        yield from strings(inner, (*path, key))


def put(document: dict, path: tuple, value) -> dict:
    document = copy.deepcopy(document)
    *way, last = path
    at = document
    for key in way:
        at = at[key]
    at[last] = value
    return document


async def test_our_own_drafts_are_accepted_as_they_are(demo, draft):
    saved = (await demo.post("/api/experiments", json=draft)).json()
    ours = {"id", "created_at"}
    assert {k: v for k, v in saved.items() if k not in ours} == {k: v for k, v in draft.items() if k not in ours}
    longest = max(len(str(v)) for v in (draft["hypothesis"], draft["intervention"]["instruction"]))
    assert longest * 2 < 1000                                       # what limits.py says about the room to spare


async def test_no_text_of_a_test_can_be_huge(harness, demo, draft):
    draft = {**draft, "suggested_by": "x", "suggested_reason": "x", "evidence": [
        {**draft["evidence"][0], "ref": "x", "value": {"value": 1, "unit": "kg", "reason": "x"}}]}
    places = list(strings(draft))
    assert len(places) > 25
    for path in places:
        answer = await demo.post("/api/experiments", json=put(draft, path, BIG))
        assert answer.status_code == 422 or (path == ("id",) and BIG not in answer.text), path
    for path, value in [(("sessions_per_arm",), 10**400), (("evidence",), draft["evidence"] * 21),
                        (("changes",), draft["changes"] * 21), (("observations",), draft["observations"] * 100),
                        (("changes", 0, "sets"), [{"reps": 1}] * 21), (("changes", 0, "set_index"), 10**400)]:
        assert (await demo.post("/api/experiments", json=put(draft, path, value))).status_code == 422, path
    body = json.dumps({**draft, "minimum_effect": 0.123}).replace("0.123", "1e999")
    assert (await demo.post("/api/experiments", content=body, headers={"Content-Type": "application/json"})
            ).status_code == 422
    async with harness.services.sessions() as db:
        assert max(len(json.dumps(doc)) for doc in await db.scalars(select(ExperimentRow.doc))) < 20_000


async def test_what_is_stored_already_stays_readable(harness, demo, draft):
    await demo.post("/api/experiments", json=draft)
    await copies(harness, ExperimentRow, 1, question=BIG, hypothesis=BIG)
    assert BIG in {e["question"] for e in (await demo.get("/api/experiments")).json()}


async def test_tests_are_capped(harness, demo, draft):
    await demo.post("/api/experiments", json=draft)
    await copies(harness, ExperimentRow, limits.MAX_WAITING_TESTS - 1)
    refused = await demo.post("/api/experiments", json=draft)
    assert (refused.status_code, refused.json()["code"]) == (409, "too_many") and "turn some down" in refused.text
    assert (await demo.post("/api/experiments/copy-0/abandon")).status_code == 200
    assert (await demo.post("/api/experiments", json=draft)).status_code == 200


async def test_turned_down_tests_make_room_and_others_do_not(harness, demo, draft):
    await demo.post("/api/experiments", json=draft)
    await copies(harness, ExperimentRow, limits.MAX_TESTS, status="abandoned")
    assert (await demo.post("/api/experiments", json=draft)).status_code == 200
    kept = [Experiment.model_validate(e) for e in (await demo.get("/api/experiments")).json()]
    assert len(kept) < limits.MAX_TESTS and [e for e in kept if e.status == "concluded"]      # the seeded one is safe
    async with harness.services.sessions() as db:
        for row in await db.scalars(select(ExperimentRow)):
            if row.doc["status"] == "abandoned":
                row.doc = {**row.doc, "started_on": "2026-01-01"}
        await db.commit()
    async with harness.services.sessions() as db:
        row = await db.scalar(select(ExperimentRow).where(ExperimentRow.id.like("copy-%")))
        await db.execute(insert(ExperimentRow), [
            {"user_id": row.user_id, "id": f"more-{i}", "created_at": row.created_at,
             "doc": {**row.doc, "id": f"more-{i}"}} for i in range(limits.SPARE)])
        await db.commit()
    refused = await demo.post("/api/experiments", json=draft)
    assert refused.status_code == 409 and str(limits.MAX_TESTS) in refused.json()["message"]


async def test_edits_are_small_and_capped(harness, demo):
    [routine, *_] = (await demo.get("/api/routines")).json()
    request = {"routine_id": routine["id"], "reason": "x", "changes": [CHANGE]}
    note = {"kind": "set_note", "exercise_index": 0, "note": "x", "title": "x", "template_id": "x", "rationale": "x"}
    for path in [("reason",), ("routine_id",), ("changes", 0, "rationale")]:
        assert (await demo.post("/api/proposals", json=put(request, path, BIG))).status_code == 422, path
    for path in strings(note):
        body = {**request, "changes": [put(note, path, BIG)]}
        assert (await demo.post("/api/proposals", json=body)).status_code == 422, path
    many = {**request, "changes": [note] * (limits.MAX_CHANGES + 1)}
    assert (await demo.post("/api/proposals", json=many)).status_code == 422

    first = (await demo.post("/api/proposals", json=request)).json()
    assert (await demo.post(f"/api/proposals/{first['id']}/apply")).json()["status"] == "applied"
    suggested = (await demo.post("/api/proposals", json=request)).json()
    await copies(harness, ProposalRow, 1, id="copy-0", suggested_by="Claude")
    async with harness.services.sessions() as db:
        row = await db.scalar(select(ProposalRow).where(ProposalRow.id == suggested["id"]))
        await db.execute(insert(ProposalRow), [
            {"user_id": row.user_id, "id": f"own-{i}", "created_at": row.created_at,
             "doc": {**row.doc, "id": f"own-{i}"}} for i in range(limits.MAX_EDITS)])
        await db.commit()
    newest = (await demo.post("/api/proposals", json=request)).json()
    left = {p["id"] for p in (await demo.get("/api/proposals")).json()}
    assert len(left) < limits.MAX_EDITS + 3 and {first["id"], "copy-0", newest["id"]} <= left


async def test_filmed_sets_are_capped(harness, demo):
    clip = {"tracked": json.loads(CLIP.read_bytes())}
    await copies(harness, AnalysisRow, limits.MAX_FILMED_SETS_DEMO - 1)
    full = await demo.post("/api/analyses", json=clip)
    assert (full.status_code, full.json()["code"]) == (409, "too_many") and "Delete one" in full.json()["message"]
    assert (await demo.delete("/api/analyses/copy-0")).status_code == 204
    assert SetAnalysis.model_validate((await demo.post("/api/analyses", json=clip)).json())


async def test_a_short_clip_cannot_pretend_to_be_hours_long(demo):
    clip = json.loads(CLIP.read_bytes())
    late = copy.deepcopy(clip["frames"][:200])
    for frame in late:
        frame["t"] += 3000
    refused = await demo.post("/api/analyses", json={"tracked": {**clip, "frames": clip["frames"] + late}})
    assert refused.status_code == 422 and "10 minutes" in refused.json()["message"]
    endless = json.dumps({"tracked": {**clip, "frames": [*clip["frames"], {**late[0], "t": 0.123456}]}})
    for t in ("1e999", "NaN"):
        answer = await demo.post("/api/analyses", content=endless.replace("0.123456", t),
                                 headers={"Content-Type": "application/json"})
        assert answer.status_code == 422, t
    for part, name, value in (("video", "fps", "1e999"), ("calibration", "metres_per_pixel", "NaN"),
                              ("video", "width", "9" * 4000)):
        body = json.dumps({"tracked": {**clip, part: {**clip[part], name: 123456}}}).replace("123456", value)
        answer = await demo.post("/api/analyses", content=body, headers={"Content-Type": "application/json"})
        assert answer.status_code == 422 and "makes no sense" in answer.json()["message"], name
