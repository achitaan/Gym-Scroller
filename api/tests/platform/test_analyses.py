import json

import pytest

from second_attempt.contracts import RepOutcome, SetAnalysis
from second_attempt.demo.seed import CLIP
from second_attempt.routes.analyses import pick_reference

from .conftest import make_settings, running

TRACKED = json.loads(CLIP.read_bytes())


@pytest.fixture
async def demo(harness):
    browser = harness.browser()
    await browser.demo()
    return browser


async def analyse(browser, **fields) -> dict:
    response = await browser.post("/api/analyses", json={"tracked": TRACKED, **fields})
    assert response.status_code == 200, response.text
    return response.json()


async def test_analyse_link_read_delete(harness, demo):
    workouts = (await demo.get("/api/workouts?limit=100")).json()
    missed, position = next(
        (w, s["index"]) for w in workouts for s in w["exercises"][0]["sets"] if s["type"] == "failure")
    link = {"linked_workout_id": missed["id"], "linked_exercise_index": 0, "linked_set_index": position}
    made = await analyse(demo, **link)
    logged = missed["exercises"][0]["sets"][position]
    assert made["load_kg"] == logged["weight_kg"] and not made["is_demo"]
    # The bundled clip was rendered with one failed rep after as many completed reps as the demo log says.
    assert sum(r["outcome"] == "completed" for r in made["reps"]) == logged["reps"]
    assert made["reps"][-1]["outcome"] == "failed"
    listed = (await demo.get("/api/analyses")).json()
    assert [a["id"] for a in listed] == [made["id"], "demo-analysis"]

    outsider = harness.browser()
    await outsider.demo()
    assert (await outsider.get(f"/api/analyses/{made['id']}")).status_code == 404
    assert (await outsider.delete(f"/api/analyses/{made['id']}")).status_code == 404
    assert (await outsider.post(f"/api/analyses/{made['id']}/experiment")).status_code == 404

    assert (await demo.delete(f"/api/analyses/{made['id']}")).status_code == 204
    assert (await demo.get(f"/api/analyses/{made['id']}")).status_code == 404
    for wrong in ({**link, "linked_set_index": 99}, {"load_kg": -5}):
        assert (await demo.post("/api/analyses", json={"tracked": TRACKED, **wrong})).status_code == 422
    unknown = await demo.post("/api/analyses", json={"tracked": TRACKED, "linked_workout_id": "nope"})
    assert unknown.status_code == 404


async def test_from_filmed_set_to_running_experiment(demo):
    draft = await demo.post("/api/analyses/demo-analysis/experiment")
    assert draft.status_code == 200, draft.text
    assert len((await demo.get("/api/experiments")).json()) == 1        # a draft is not stored
    saved = (await demo.post("/api/experiments", json=draft.json())).json()
    assert saved["status"] == "proposed" and saved["is_demo"]
    assert saved["observations"] == draft.json()["observations"]        # traceable baseline sessions are kept
    started = (await demo.post(f"/api/experiments/{saved['id']}/start")).json()
    assert started["status"] == "running" and all(o["arm"] == "baseline" for o in started["observations"])
    early = (await demo.post(f"/api/experiments/{saved['id']}/conclude")).json()
    assert early["result"]["verdict"] == "inconclusive" and early["result"]["n_intervention"] == 0


async def test_upload_needs_consent(demo):
    refused = await demo.post("/api/analyses/upload", files={"file": ("a.mp4", b"x")}, data={"lift": "squat"})
    assert refused.status_code == 422 and "agree" in refused.json()["message"]


async def test_upload_without_models_says_so(tmp_path):
    async with running(make_settings(tmp_path, model_dir=str(tmp_path))) as harness:
        browser = harness.browser()
        await browser.demo()
        answer = await browser.post("/api/analyses/upload", files={"file": ("a.mp4", b"x")},
                                    data={"lift": "squat", "consent": "true"})
        assert answer.status_code == 501 and answer.json()["code"] == "vision_unavailable"


async def test_reference_is_fast_close_in_load_and_never_the_demo_clip(demo):
    base = SetAnalysis.model_validate(await analyse(demo, load_kg=150))

    def variant(name, load, speed, **changes):
        metrics = base.metrics.model_copy(update={
            "best_mean_velocity": base.metrics.best_mean_velocity.model_copy(update={"value": speed})})
        return base.model_copy(update={"id": name, "load_kg": load, "metrics": metrics, **changes})
    slow, fast = variant("slow", 150, 0.3), variant("fast", 152.5, 0.5)
    light, synthetic = variant("light", 120, 0.9), variant("synthetic", 150, 0.9, is_demo=True)
    failed = variant("failed", 150, 0.9, reps=[r for r in base.reps if r.outcome is RepOutcome.failed])
    assert pick_reference([slow, fast, light, synthetic, failed], 150).id == "fast"
    assert pick_reference([slow, fast], None) is None
    assert pick_reference([light], 150) is None
