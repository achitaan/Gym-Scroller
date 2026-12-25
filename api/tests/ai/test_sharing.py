"""An app that may see filmed sets only must not learn anything that came from Hevy."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from second_attempt.ai.call import Call
from second_attempt.ai.facts import camera_only
from second_attempt.analysis.comparison import compare
from second_attempt.analysis.failure import explain
from second_attempt.contracts import FailurePattern, Lift, LoggedSet, RoutineChange, SimilarSet
from second_attempt.intelligence import experiments

from ..fake_hevy import data
from .conftest import ALL, FILM, SET, filmed

# Weights nobody would type by chance: 181.85 kg is 401 lb, 187.35 kg is 413 lb, 191.85 kg is 423 lb.
LOGGED, LINKED, OTHER, TYPED = 181.85, 187.35, 191.85, 142.6
WORD = "SENTINEL"
SENTINELS = [WORD, "181.8", "181.9", "401 lb", "187.3", "187.4", "413 lb", "191.8", "191.9", "423 lb", "s-w0",
             "Squat (Barbell)", "Pause Squat", "D04AC939", "sentinel-routine", "load_jump", "Epley", "imperial"]
WHY = "The bar stopped at the same height in every rep."


@pytest.fixture
async def seeded(harness):
    """Unmistakable numbers and names in every place that Hevy data can come from."""
    from .conftest import Lifter, _user_id
    now = datetime.now(UTC)
    workouts = []
    for i in range(16):
        sets = [data.workout_set(0, LOGGED, 3, rpe=9), data.workout_set(1, LOGGED, 3, rpe=9)]
        workouts.append(data.workout(f"s-w0{i:02d}", now - timedelta(days=2 + 4 * i), [(data.SQUAT, sets)], WORD)
                        | {"title": f"{WORD} workout"})
    routine = data.routine("sentinel-routine") | {"title": f"{WORD} routine"}
    harness.hevy.workouts["u1"], harness.hevy.routines["u1"] = workouts, [routine]
    harness.hevy.weights["u1"] = [data.body_measurement(str(now.date()), 191.85)]
    browser = harness.browser()
    await browser.connect(harness.hevy, "u1", measurements=1)
    synced = await browser.post("/api/sync")
    assert synced.json()["workouts"] == 16
    lifter = Lifter(harness, browser, await _user_id(harness, "u1"))
    await lifter.set_units("imperial")

    source = filmed()
    history = [SimilarSet(workout_id="s-w000", workout_title=f"{WORD} workout", day=now.date(), similarity=1,
                          exercise_title=f"{WORD} squat", set=LoggedSet(index=0, weight_kg=LOGGED, reps=3), why=WORD)]
    failure = explain(Lift.squat, source.trajectory, source.reps, source.metrics, source.comparison, LINKED, history)
    text = failure.model_dump_json()
    assert FailurePattern.load_jump in {h.pattern for h in failure.hypotheses} and str(LOGGED) in text
    comparison = source.comparison.model_copy(update={
        "reference_label": f"Your fastest rep from 12 Nov 2026 at {OTHER} kg (rep 2)", "reference_rep": 2})
    linked = {"linked_workout_id": "s-w000", "linked_exercise_index": 0, "linked_set_index": 1}
    async with lifter.repo() as repo:
        await repo.save_analysis(source.model_copy(update={
            "id": "linked", "load_kg": LINKED, "failure": failure, "comparison": comparison, "is_demo": False,
            **linked}))
        await repo.save_analysis(source.model_copy(update={
            "id": "typed", "load_kg": TYPED, "is_demo": False, **dict.fromkeys(linked)}))
    async with lifter.ai(ALL) as ai:        # what an app that sees everything left behind
        await ai.note("You lifted {1}.", "set:linked/load", title=f"{WORD} note")
        await ai.read("suggest_test", set_id="linked", why=f"{WORD} {WHY}")
        await ai.read("suggest_routine_change", routine_id="sentinel-routine", reason=f"{WORD} reason", edits=[
            {"kind": "remove_set", "template_id": data.SQUAT, "exercise_index": 0, "set_index": 2, "why": "Less"}])
    draft = (await browser.post("/api/analyses/linked/experiment")).json()
    created = (await browser.post("/api/experiments", json=draft)).json()
    assert (await browser.post(f"/api/experiments/{created['id']}/start")).status_code == 200
    planned = await browser.post("/api/calls", json={"lift": "squat", "weight_kg": LOGGED, "reps": 2})
    lifter.call_id = planned.json()["id"]
    harness.hevy.requests.clear()
    lifter.test_id = created["id"]
    return lifter


async def test_the_sentinels_are_really_there(seeded):
    """Without this, the next test could pass because nothing was seeded."""
    async with seeded.ai(ALL) as ai:
        for name, arguments in (("overview", {}), ("get_filmed_set", {"set_id": "linked"}),
                                ("lift_progress", {"lift": "squat"}), ("list_routines", {}),
                                ("get_routine", {"routine_id": "sentinel-routine"}), ("list_tests", {}),
                                ("find_exercise", {"query": "squat"}), ("get_test", {"test_id": seeded.test_id}),
                                ("open_calls", {})):
            await ai.read(name, **arguments)
        wire = "".join(ai.wire)
        for seen in (WORD, "181.", "401 lb", "187.", "413 lb", "191.", "Pause Squat", data.SQUAT, "load_jump", "Epley"):
            assert seen in wire, seen
        assert f"{WORD} workout" not in wire            # even then, no list of workouts


@pytest.mark.parametrize("kind", ["claude", "chatgpt", "other"])
async def test_film_only_never_shows_anything_from_hevy(seeded, kind):
    scopes = FILM if kind == "claude" else ALL          # a token cannot get more than the app's kind allows
    calls = {
        "overview": [{}], "list_filmed_sets": [{}, {"lift": "squat"}],
        "get_filmed_set": [{"set_id": "linked"}, {"set_id": "typed"}, {"set_id": "nope"}],
        "lift_progress": [{"lift": "squat"}], "list_tests": [{}],
        "get_test": [{"test_id": seeded.test_id}, {"test_id": "nope"}], "plan_meet": [{}, {"sex": "male"}],
        "list_routines": [{}], "get_routine": [{"routine_id": "sentinel-routine"}, {"routine_id": "nope"}],
        "find_exercise": [{"query": "squat"}],
        "leave_note": [{"title": "A note", "body": body, "evidence": [ref], **more} for body, ref, more in (
            ("The bar stopped {1} of the way up.", "set:linked/rep:4/sticking_height", {}),
            ("The bar was slow at this load.", "set:linked/load", {}),
            ("The bar weighed {1}.", "set:linked/finding", {}),
            ("The max went up a lot.", "lift:squat/current_e1rm", {}),
            ("The test has worked out.", f"test:{seeded.test_id}/effect", {}),
            ("The test has worked out.", "set:linked/finding", {"test_id": seeded.test_id}))],
        "suggest_test": [
            {"set_id": "linked", "why": WHY}, {"set_id": "typed", "why": WHY},
            {"set_id": "linked", "why": "You lifted 987 kg."},
            {"set_id": "linked", "why": WHY, "change": {"label": "Pin squats", "instruction": "Do 3 sets of 3."}},
            {"set_id": "linked", "why": WHY, "change": {
                "label": "Pause squats", "instruction": "Do 3 sets of 3.",
                "exercise": {"template_id": "PAUSE", "sets": [{"reps": 3}]}}}],
        "open_calls": [{}],
        "predict_set": [{"call_id": seeded.call_id, "chance": 0.8, "reason": "It looks close to recent sets."},
                        {"call_id": "nope", "chance": 0.8, "reason": "It looks close to recent sets."}],
        "suggest_routine_change": [{"routine_id": "sentinel-routine", "reason": "Fewer sets this week", "edits": [
            {"kind": "remove_set", "template_id": data.SQUAT, "exercise_index": 0, "set_index": 2, "why": "Less"}]}]}
    async with seeded.ai(scopes, kind=kind, connection="film") as ai:
        tools = (await ai.client.list_tools()).tools
        assert calls.keys() == {t.name for t in tools}
        answers = {}
        for name, variants in calls.items():
            answers[name] = [await ai._call(name, arguments) for arguments in variants]
        wire = "\n".join([*ai.wire, *(t.model_dump_json() for t in tools)])
        for prompt in (await ai.client.list_prompts()).prompts:
            wire += (await ai.client.get_prompt(prompt.name, {})).model_dump_json()
        # Guessing does not help either: a right load is refused like a wrong one.
        right, wrong = [await ai.refused("suggest_test", set_id="linked", why=f"You lifted {kg} kg.")
                        for kg in (LINKED, 987)]
        assert right.replace(str(LINKED), "987") == wrong
        refusal = await ai.no_note("The jump in load was large.", "set:linked/cause/load_jump")
        assert 'There is no "cause/load_jump" in set:linked' in refusal and refusal.count("load_jump") == 1
    assert [s for s in [*SENTINELS, str(LINKED), "PAUSE"] if s in wire] == []
    # A test of the same app counts as its own only if the camera alone measures it. This one was built from the log.
    assert answers["overview"][0].structured_content["waiting_for_the_user"] == []
    # That there is a load is said, also in the list. Which one is not.
    assert answers["get_filmed_set"][0].structured_content["load_is_hidden"].startswith("In the training log")
    listed = {s["set_id"]: s["load"] for s in answers["list_filmed_sets"][0].structured_content["sets"]}
    assert listed == {"linked": "In the training log, which is not shared with you.", "typed": "142.6 kg (314 lb)"}
    # It still does its work: the camera's numbers, and the load the user typed for a set that is not linked.
    assert "39.4 ± 2.0%" in wire and "142.6 kg (314 lb)" in wire
    assert not answers["get_filmed_set"][0].structured_content["reps"] == []
    assert [a.is_error for a in answers["leave_note"]] == [False, True, True, True, True, True]
    assert [a.is_error for a in answers["suggest_test"]] == [False, False, True, False, True]
    for name in calls.keys() - {"overview", "list_filmed_sets", "get_filmed_set", "leave_note", "suggest_test"}:
        for answer in answers[name]:
            assert answer.is_error and "not shared with you" in answer.content[0].text
    assert seeded.harness.hevy.requests == []


async def test_an_app_is_known_by_its_connection_and_not_by_its_name(demo):
    """A film-only app that calls itself Claude next to the real one. With a short log, tests are measured on film."""
    async with demo.repo() as repo:
        await repo.delete_workouts([w.id for w in (await repo.workouts())[4:]])
    change = {"label": "Fewer squats on your Upper Lower B day", "instruction": "Do 3 sets of 3 at RPE 7."}
    same = {"set_id": "demo-analysis", "why": WHY}
    async with demo.ai(ALL, connection="real") as real:
        seen = await real.read("suggest_test", **same, change=change)
        assert seen["measured_by"] == "Speed at the sticking point"
        ours = await real.read("suggest_test", **same)
        await real.note("The bar was slow.", f"{SET}/finding", title="Upper Lower B")
        assert len((await real.read("overview"))["waiting_for_the_user"]) == 2
    async with demo.ai(FILM, connection="stranger") as other:
        overview = await other.read("overview")
        assert overview["waiting_for_the_user"] == [] and overview["notes"] == "Notes left here by you: 0."
        mine = await other.read("suggest_test", **same)
        assert mine["warnings"] == [] and "already_waiting" not in mine
        assert mine["test_id"] != ours["test_id"] and mine["stored"].startswith("Suggested")
        again = await other.read("suggest_test", **same)
        assert again["test_id"] == mine["test_id"] and "already suggested" in again["stored"]
        assert len((await other.read("overview"))["waiting_for_the_user"]) == 1
        assert "Upper Lower" not in "".join(other.wire)
    stored = {e["id"]: e["connection_id"] for e in (await demo.browser.get("/api/experiments")).json()}
    assert (stored[ours["test_id"]], stored[mine["test_id"]]) == ("real", "stranger")


def test_its_own_test_is_still_hidden_when_the_log_is_in_it():
    asked = Call(None, "Claude", "claude", "c1", training=False)
    seen = experiments.design(filmed(), None, [], datetime.now(UTC), "t").model_copy(update={
        "suggested_by": "Claude", "connection_id": "c1"})
    assert asked.own_film_test(seen)
    change = RoutineChange(kind="add_set", rationale="More")
    for update in ({"metric": "e1rm"}, {"changes": [change]}, {"pattern": FailurePattern.load_jump},
                   {"connection_id": "c2"}, {"connection_id": None}):
        assert not asked.own_film_test(seen.model_copy(update=update)), update
    assert not Call(None, "Claude", "claude", "", training=False).own(seen.model_copy(update={"connection_id": ""}))


@pytest.mark.parametrize("rep", [1, 4])     # one that was made, one that was missed
async def test_a_reference_of_another_clip_does_not_tell_the_load(lifter, rep):
    """It is picked for its load. A set with one and a set without one must look the same."""
    source = filmed()
    alone = [r for r in source.reps if r.index == rep]
    with_reference = compare(source.trajectory, alone, source)
    assert "kg" in with_reference.reference_label
    if rep == 4:
        assert with_reference.diverges_at.value is not None         # it would show in the finding too
    async with lifter.repo() as repo:
        for name, comparison in (("near", with_reference), ("far", None)):
            failure = explain(source.lift, source.trajectory, alone, source.metrics, comparison, LINKED, [])
            await repo.save_analysis(source.model_copy(update={
                "id": name, "reps": alone, "comparison": comparison, "failure": failure, "load_kg": LINKED,
                "linked_workout_id": "w0000", "is_demo": False}))
    async with lifter.ai(FILM) as ai:
        near, far = [str(await ai.read("get_filmed_set", set_id=name)).replace(name, "ID") for name in ("near", "far")]
        assert near == far and "A rep of another video is found by its load" in near and "comparison/" not in near
        listed = {line.pop("set_id"): line for line in (await ai.read("list_filmed_sets"))["sets"]}
        assert listed["near"] == listed["far"] and "reference" not in listed["near"]["finding"]
        for ref in ("comparison/summary", "comparison/diverges_at"):
            near, far = [(await ai.no_note("The bar was slow.", f"set:{name}/{ref}")).replace(name, "ID")
                         for name in ("near", "far")]
            assert near == far and "There is no" in near
    async with lifter.ai(ALL) as ai:            # with the log shared it is all there
        assert "kg" in (await ai.read("get_filmed_set", set_id="near"))["comparison"]["reference"]


@pytest.mark.parametrize(("kind", "scopes", "says"), [
    ("claude", FILM, "tick"), ("chatgpt", ALL, "not possible with this app yet"), ("other", ALL, "not possible"),
    ("chatgpt", FILM, "Hevy's own connector")])
async def test_the_reason_can_be_passed_on(lifter, kind, scopes, says):
    async with lifter.ai(scopes, kind=kind) as ai:
        refusal = await ai.refused("lift_progress", lift="squat")
        assert says.lower() in refusal.lower() and "Tell the user" in refusal
        sharing = (await ai.read("overview"))["sharing"]
        assert sharing["training"] == "not shared" and says.lower() in sharing["why_not"].lower()
        assert ("tick" in refusal) is (kind == "claude")


async def test_the_demo_may_go_to_any_app(demo):
    async with demo.ai(ALL, kind="chatgpt") as ai:
        assert (await ai.read("lift_progress", lift="squat"))["verdict"]
    async with demo.ai(FILM, kind="claude") as ai:
        await ai.refused("lift_progress", lift="squat")


def test_without_the_log_the_explanations_are_worked_out_again():
    source = filmed(id="x", linked_workout_id="w1", load_kg=150.0)
    seen = camera_only(source)
    assert seen.load_kg is None and seen.linked_workout_id is None
    again = explain(source.lift, source.trajectory, source.reps, source.metrics, source.comparison, None, [],
                    source.issues)
    assert seen.failure == again and all(e.source != "hevy" for h in again.hypotheses
                                         for e in [*h.evidence, *h.counter_evidence])
    assert camera_only(filmed(linked_workout_id=None, load_kg=150.0)).load_kg == 150.0


def test_without_the_log_the_verdict_does_not_tell_that_there_is_one():
    source = filmed(id="x", linked_workout_id="w1", load_kg=150.0)
    lighter = SimilarSet(workout_id="w0", workout_title="", day=date(2026, 12, 1), exercise_title="", similarity=0.9,
                         set=LoggedSet(index=0, weight_kg=140, reps=4), why="")
    with_log = explain(source.lift, source.trajectory, source.reps, source.metrics, source.comparison, 150.0, [lighter],
                       source.issues)
    assert with_log.runner_up is FailurePattern.load_jump and "the load was a big jump" in with_log.summary
    seen = camera_only(source.model_copy(update={"failure": with_log})).failure
    assert not seen.settled and seen.runner_up is FailurePattern.fatigue_decay
    assert "load" not in seen.summary + seen.open_because and "you slowed down over the set" in seen.open_because
