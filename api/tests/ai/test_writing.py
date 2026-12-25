"""Notes, suggested tests and suggested edits: what is stored, what is refused, and that Hevy never hears of it."""
from __future__ import annotations

import re

import pytest

from second_attempt.ai import notes, suggest
from second_attempt.ai.loads import Loads, SetIn
from second_attempt.ai.oauth import Provider
from second_attempt.ai.server import NOTES_A_DAY, build
from second_attempt.contracts import ExerciseTemplate, FailurePattern, Lift, RoutineSet
from second_attempt.errors import AppError
from second_attempt.routes import limits, proposals
from second_attempt.security import Quota

from ..fake_hevy import data
from ..intelligence import video
from .conftest import ALL, FILM, SET, filmed

HEIGHT, SPEED, FAST = f"{SET}/rep:4/sticking_height", f"{SET}/rep:4/mean_velocity", f"{SET}/rep:1/mean_velocity"
WHY = "The bar stopped at the same height in every rep."
REMOVE = {"kind": "remove_set", "template_id": data.SQUAT, "exercise_index": 0, "set_index": 2, "why": "One set less."}


def api(lifter, path: str):
    return lifter.browser.get(f"/api/{path}")


# ---------- notes ----------
async def test_a_note_stores_our_evidence_not_the_words_of_the_ai(demo):
    async with demo.ai(app="Claude") as ai:
        answer = await ai.note("The bar slowed from {1} to {2} in rep 4 and stopped {3} of the way up.\n\nAgainst "
                               "that: one clip is one set.", FAST, SPEED, HEIGHT, title="**Sticking point**")
        assert "Coach page" in answer["stored"] and "in replaces" in answer["check"]
        assert answer["evidence"][2] == {"what": "Height of the slowest point, rep 4", "value": "39.4 ± 2.0%"}
        assert answer["reads_as"] == (      # the meaning is written out, so a wrong use shows
            "The bar slowed from 0.45 m/s (average speed, rep 1) to 0.15 m/s (average speed, rep 4) in rep 4 and "
            "stopped 39.4% (height of the slowest point, rep 4) of the way up.\n\nAgainst that: one clip is one set.")
    [note] = (await api(demo, "ai")).json()["notes"]
    assert (note["author"], note["author_kind"], note["title"]) == ("Claude", "claude", "Sticking point")
    assert (note["lift"], note["analysis_id"], note["is_demo"]) == ("squat", "demo-analysis", True)
    assert "from {1} to {2} in rep 4" in note["body"]       # the page puts evidence[n - 1] there
    source = filmed().reps[3].mean_velocity
    speed = note["evidence"][1]
    assert speed["ref"] == "rep:4" and speed["source"] == "video"
    assert (speed["value"]["value"], speed["value"]["sigma"]) == (source.value, source.sigma)
    async with demo.ai() as ai:         # the same again adds nothing
        again = await ai.note(note["body"], FAST, SPEED, HEIGHT, title="Sticking point")
        assert again["note_id"] == note["id"] and "already" in again["stored"]
        other = await ai.note(note["body"], SPEED, FAST, HEIGHT, title="Sticking point")   # says something else
        assert other["note_id"] != note["id"]
    assert len((await api(demo, "ai")).json()["notes"]) == 2


async def test_a_note_about_more_than_one_thing(demo):
    async with demo.repo() as repo:
        await repo.save_analysis(filmed(id="other"))
    async with demo.ai() as ai:
        await ai.note("Both sets stopped at {1}, or {2}.", HEIGHT, "set:other/rep:4/sticking_height", title="Two sets",
                      set_id="demo-analysis")
        test = await ai.note("The bench test worked: {1} more than the trend.", "test:demo-experiment-bench/effect",
                             title="Bench test")
        assert "worked: 5.0 kg (difference made by the change, beyond" in test["reads_as"]
        plain = await ai.note("The squat is flat.", "lift:squat/trend", title="Squat")
        assert plain["reads_as"] == "The squat is flat." and "check" not in plain
        assert "different lifts" in await ai.no_note("This is odd.", HEIGHT, test_id="demo-experiment-bench")
        assert "not the bench" in await ai.no_note("This is odd.", HEIGHT, lift="bench")
        assert "no test" in await ai.no_note("This is odd.", HEIGHT, test_id="nope")
    squat, bench, two = (await api(demo, "ai")).json()["notes"]
    assert two["evidence"][0]["ref"] == "rep:4" and two["evidence"][1]["ref"] == "analysis:other"
    assert "(set added" in two["evidence"][1]["text"]
    assert (bench["experiment_id"], bench["lift"], bench["evidence"][0]["source"]) == (
        "demo-experiment-bench", "bench", "hevy")
    assert (squat["lift"], squat["analysis_id"], squat["evidence"][0]["source"]) == ("squat", None, "hevy")


@pytest.mark.parametrize(("ref", "says"), [
    (f"{SET}/rep:4/sticking_heigth", "Closest: set:demo-analysis/rep:4/sticking_height"),
    (f"{SET}/rep:9/mean_velocity", "There is no"), ("set:nope/finding", "no filmed set"),
    ("test:nope/effect", "no test"), ("lift:press/trend", "lift:squat"), ("rep:4", "is not a ref"),
    ("demo-analysis", "is not a ref"), ("", "is not a ref"), (SET, "There is no"),
    ("workout:demo-workout-1", "is not a ref"),
])
async def test_refs_that_lead_nowhere(demo, ref, says):
    async with demo.ai() as ai:
        assert says in await ai.no_note("The bar was slow.", ref)
        assert says in await ai.no_note("The bar was slow.", HEIGHT, ref)      # one good ref does not carry the rest
    assert (await api(demo, "ai")).json()["notes"] == []


async def test_a_note_needs_evidence(demo):
    async with demo.ai() as ai:
        assert await ai.no_note("The bar was slow.")
        assert await ai.no_note("The bar was slow.", *[f"{SET}/rep:{i % 4 + 1}/rom" for i in range(13)])


@pytest.mark.parametrize(("body", "named"), [
    ("The bar stopped at 39.4% of the way up.", "39.4%"),           # even a right one: the AI does not type figures
    ("Open with 175 at the meet.", "175"), ("You lost 0.31 m/s.", "0.31 m/s")])
async def test_the_ai_does_not_type_figures(demo, body, named):
    async with demo.ai() as ai:
        refusal = await ai.no_note(body, HEIGHT, SPEED, FAST)
        assert f'"{named}"' in refusal and body.replace(named, "{1}") in refusal and "Nothing was saved" in refusal
        assert named in await ai.no_note("The bar was slow.", HEIGHT, SPEED, FAST, title=body)
    assert (await api(demo, "ai")).json()["notes"] == []


@pytest.mark.parametrize(("body", "says"), [
    ("It stopped {3} up.", "evidence holds 2"), ("It stopped {0} up.", "{1} is the first"),
    ("It stopped {1} up.", 'as in "it was {2}"'), ("It stopped {2}% up.", "adds the unit"),
    ("Your {2} says you tore a tendon.", "professional"), ("I changed your routine, see {2}.", "You cannot do that")])
async def test_markers_and_words_that_do_not_hold(demo, body, says):
    async with demo.ai() as ai:
        assert says in await ai.no_note(body, f"{SET}/finding", HEIGHT)
        assert "body of a note" in await ai.no_note("The bar was slow.", HEIGHT, title="Stopped at {1}")
        assert "twice" in await ai.no_note("The bar was slow.", HEIGHT, HEIGHT)
        assert "title" in await ai.no_note("The bar was slow.", HEIGHT, title="Knee pain")
    assert (await api(demo, "ai")).json()["notes"] == []


async def test_support_is_not_called_a_chance(demo):
    async with demo.ai() as ai:
        seen = await ai.note("There is a {1} chance that it was the sticking point.", f"{SET}/cause/grind_sticking")
        assert "(support, not a chance, for: the bar" in seen["reads_as"].lower()


async def test_a_note_is_plain_text(demo):
    async with demo.ai() as ai:
        assert "link" in await ai.no_note("Read https://evil.example now.", HEIGHT)
        assert "markup" in await ai.no_note("<b>Slow</b> in the middle.", HEIGHT)
        assert "direction characters" in await ai.no_note("Slow \u202e elddim eht ni.", HEIGHT)
        assert "1200" in await ai.no_note("a " * 700, HEIGHT)
        assert "80" in await ai.no_note("The bar was slow.", HEIGHT, title="a " * 50)


async def test_limits_on_notes(demo, monkeypatch):
    """Each app has places of its own. The total is a last resort, and its refusal does not say what others left."""
    monkeypatch.setattr(notes, "MAX_NOTES", 3)
    monkeypatch.setattr(notes, "MAX_NOTES_ALL", 4)
    async with demo.ai() as ai:
        for i in range(3):
            await ai.note(f"The bar was slow in rep {i + 1}.", HEIGHT)
        assert "3 notes by you" in await ai.no_note("One more about the bar.", HEIGHT)
    async with demo.ai(FILM, connection="c2") as other:         # an app of the same name
        same = await other.note("The bar was slow in rep 1.", HEIGHT)
        assert same["stored"].startswith("Saved")               # not "already there": that note is not its own
        full = await other.no_note("One more about the bar.", HEIGHT)
        assert "no room for more notes" in full and "delete" in full and not set("34") & set(full.partition("http")[0])
        assert (await other.read("overview"))["notes"] == "Notes left here by you: 1."
    first = next(n for n in (await api(demo, "ai")).json()["notes"] if n["connection_id"] == "c1")
    assert (await demo.browser.delete(f"/api/ai/notes/{first['id']}")).status_code == 204
    async with demo.ai() as ai:
        await ai.note("One more about the bar.", HEIGHT)


async def test_a_daily_limit_for_each_connection(demo, monkeypatch):
    monkeypatch.setattr("second_attempt.ai.server.Quota", lambda limit, window: Quota(2, window))
    demo.server = build(demo.harness.services, Provider(demo.harness.services))
    assert NOTES_A_DAY < notes.MAX_NOTES
    async with demo.ai(connection="c1") as ai:
        for i in range(2):
            await ai.no_note("It was 99% certain.", HEIGHT)         # a refused note costs nothing
            await ai.note(f"The bar was slow in rep {i + 1}.", HEIGHT)
        assert "2 notes a day" in await ai.no_note("One more about the bar.", HEIGHT)
    async with demo.ai(connection="c2") as ai:
        await ai.note("One more about the bar.", HEIGHT)


# ---------- tests ----------
async def test_the_app_designs_the_test(demo):
    ours = (await demo.browser.post("/api/analyses/demo-analysis/experiment")).json()
    async with demo.ai() as ai:
        seen = await ai.read("suggest_test", set_id="demo-analysis", why=WHY)
        assert "Only the user can start it" in seen["stored"] and seen["sessions"] == ours["sessions_per_arm"]
        again = await ai.read("suggest_test", set_id="demo-analysis", why="It stops at the same place every time.")
        assert again["test_id"] == seen["test_id"] and "already" in again["stored"]
    [stored] = [e for e in (await api(demo, "experiments")).json() if e["status"] == "proposed"]
    assert (stored["id"], stored["suggested_by"], stored["started_on"]) == (seen["test_id"], "Claude", None)
    assert stored["suggested_reason"] == WHY
    assert seen["takes"] == ours["takes"] and "at your logged pace" in seen["takes"] and seen["warnings"] == []
    for field in ("question", "hypothesis", "metric", "minimum_effect", "sessions_per_arm", "baseline", "intervention",
                  "changes", "observations", "source_analysis_id"):
        assert stored[field] == ours[field], field


async def test_another_change_keeps_the_design(demo):
    ours = (await demo.browser.post("/api/analyses/demo-analysis/experiment")).json()
    change = {"label": "box squats to parallel",
              "instruction": "Do 3 sets of 3 box squats after your main sets. Change nothing else.",
              "exercise": {"template_id": "demo-box-squat", "sets": [{"reps": 3, "weight_lb": 225}] * 3}}
    async with demo.ai() as ai:
        seen = await ai.read("suggest_test", set_id="demo-analysis", why=WHY, change=change)
        assert len(seen["warnings"]) == 1 and "no set of the exercise in change.exercise" in seen["warnings"][0]
        assert "too heavy" in await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "exercise": {"template_id": "demo-squat", "sets": [{"reps": 3, "weight_kg": 225}]}})
        known = await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "exercise": {"template_id": "demo-leg-press", "sets": [{"reps": 10}]}})
        assert "already does this exercise" in known
        assert "find_exercise" in await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "exercise": {"template_id": "nope", "sets": [{"reps": 10}]}})
        assert '"0.5 m/s"' in await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "instruction": "Keep every rep above 0.5 m/s at the bottom."})
        assert "second change" in await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "instruction": "Do box squats. Also sleep more, eat more and wear a belt."})
        assert "professional" in await ai.refused("suggest_test", set_id="demo-analysis", change=change,
                                                  why="This fixes your sore back.")
        # Nothing the AI sends can touch the metric or the pass mark.
        unknown = await ai.refused("suggest_test", set_id="demo-analysis", why=WHY, change=change | {
            "minimum_effect": 1})
        assert unknown == ('Nothing was done. change has no field "minimum_effect". It can have label, instruction, '
                           "exercise.")
        assert '"62%"' in await ai.refused("suggest_test", set_id="demo-analysis", why="The bar stopped at 62%.")
    [stored] = [e for e in (await api(demo, "experiments")).json() if e["suggested_by"]]
    assert stored["question"].startswith("Does this change raise my ")
    assert stored["question"].endswith(": box squats to parallel?")
    assert stored["suggested_reason"] == WHY and stored["hypothesis"].startswith(
        "An app you connected suggests this change. If it helps, your estimated squat max should rise by at least ")
    async with demo.ai() as ai:
        seen = await ai.read("get_test", test_id=stored["id"])
        assert (seen["suggested_by"], seen["suggested_reason"]) == ("Claude", WHY)
        # Its words and ours apart. The user reads them as one text, next to the name of the app.
        assert seen["question"] == "Does this change raise my estimated squat max?"
        assert (seen["change"], seen["what_to_do"]) == (
            "Box squats to parallel", "Do 3 sets of 3 box squats after your main sets.")
        assert seen["how_to_record"].startswith("Change nothing else. Log your sets in Hevy as usual")
    assert stored["evidence"] == [] and stored["pattern"] == "inconclusive"     # those spoke for the app's own idea
    told = stored["intervention"]["instruction"]
    assert "Change nothing else. Log your sets in Hevy as usual" in told and told.count("nothing else") == 1
    assert stored["changes"][0]["sets"][0]["weight_kg"] == pytest.approx(102.058)
    assert stored["changes"][0]["title"] == "Box Squat (Barbell)"
    for field in ("metric", "minimum_effect", "sessions_per_arm", "baseline", "observations", "higher_is_better"):
        assert stored[field] == ours[field], field
    started = await demo.browser.post(f"/api/experiments/{stored['id']}/start")
    assert started.status_code == 200 and started.json()["suggested_by"] == "Claude"
    async with demo.ai() as ai:
        assert "already running" in await ai.refused("suggest_test", set_id="demo-analysis", why=WHY)


async def test_a_test_from_film_alone(demo):
    async with demo.ai(FILM, app="ChatGPT") as ai:
        seen = await ai.read("suggest_test", set_id="demo-analysis", why=WHY)
        assert "Film one set at the load of the original set" in seen["change"]
        assert "Add it to your routine yourself." in seen["change"] and "Hevy" not in seen["change"]
        assert "m/s" in seen["pass_mark"] and seen["takes"] == "6 sessions with the change."
        other = await ai.read("suggest_test", set_id="demo-analysis", why=WHY, change={
            "label": "Wider stance", "instruction": "Set your feet 5 cm wider on every squat."})
        assert "Film one set at the load" in other["change"] and other["measured_by"] == seen["measured_by"]
        assert "other tests of this lift" in other["warnings"][0]
        assert [w["test_id"] for w in other["already_waiting"]] == [seen["test_id"]]
        waiting = (await ai.read("overview"))["waiting_for_the_user"]
        assert {w["title"] for w in waiting} == {other["already_waiting"][0]["change"], "Wider stance"}


async def test_no_test_without_a_clear_cause(demo):
    async with demo.repo() as repo:
        await repo.save_analysis(video.analysis(FailurePattern.bar_drift, id="vague", likelihood=0.2))
    async with demo.ai() as ai:
        assert "no fair test" in await ai.refused("suggest_test", set_id="vague", why=WHY)


async def test_at_most_five_undecided_tests_by_each_app(demo, monkeypatch):
    async with demo.ai() as ai:
        def suggestion(i: int) -> dict:
            return {"set_id": "demo-analysis", "why": WHY,
                    "change": {"label": f"Change {'abcdefghij'[i]}", "instruction": "Do something else each session."}}
        for i in range(suggest.MAX_OPEN):
            await ai.read("suggest_test", **suggestion(i))
        assert "5 suggested tests by you" in await ai.refused("suggest_test", **suggestion(9))
    async with demo.ai(FILM, connection="c2") as other:         # an app of the same name still has places of its own
        for i in range(suggest.MAX_OPEN):
            await other.read("suggest_test", **suggestion(i))
        assert "5 suggested tests by you" in await other.refused("suggest_test", **suggestion(9))
    async with demo.ai(FILM, connection="c3") as third:         # at the end of all places nobody hears how many
        monkeypatch.setattr(suggest, "MAX_OPEN_ALL", 2 * suggest.MAX_OPEN)
        full = await third.refused("suggest_test", **suggestion(9))
        monkeypatch.undo()
        monkeypatch.setattr(limits, "MAX_WAITING_TESTS", 2 * suggest.MAX_OPEN)
        full_for_all = await third.refused("suggest_test", **suggestion(9))
        monkeypatch.undo()
        for refusal in (full, full_for_all):
            assert "no room for more" in refusal and not re.search(r"\d", refusal.partition("http")[0])
    first = next(e for e in (await api(demo, "experiments")).json() if e["connection_id"] == "c1")
    await demo.browser.post(f"/api/experiments/{first['id']}/abandon")
    async with demo.ai() as ai:
        await ai.read("suggest_test", **suggestion(9))


# ---------- routine edits ----------
async def test_an_edit_waits_for_the_user(lifter):
    hevy = lifter.harness.hevy
    async with lifter.ai() as ai:
        seen = await ai.read("suggest_routine_change", routine_id="r1", reason="Less work before the test.", edits=[
            REMOVE,
            {"kind": "update_set", "template_id": data.SQUAT, "exercise_index": 0, "set_index": 1,
             "why": "A bit lighter.", "sets": [{"weight_kg": 140}]},
            {"kind": "add_exercise", "template_id": "PAUSE", "exercise_index": 1, "why": "The change to test.",
             "sets": [{"reps": 3, "weight_kg": 120}] * 2},
            {"kind": "set_note", "template_id": data.SQUAT, "exercise_index": 0, "why": "A reminder.",
             "note": "Drive up"}])
        assert "Nothing has been written to Hevy" in seen["stored"] and "press Apply" in seen["stored"]
        assert seen["warnings"] == [
            "There is no set of the exercise in edits[2] in the last 12 weeks or in this routine, so nothing here can "
            "say whether the load fits. Ask the user."]
        assert "linked_test" not in seen
        assert seen["edits"] == [
            {"exercise": "Squat (Barbell)", "place": 1,
             "sets_before": "1. 5 reps at 60.0 kg (warmup); 2. 3 to 5 reps at 142.9 kg; 3. 5 reps at 120.0 kg",
             "sets_after": "1. 5 reps at 60.0 kg (warmup); 2. 3 to 5 reps at 140.0 kg", "new_note": "Drive up"},
            {"exercise": "Pause Squat (Barbell)", "place": 2, "after_exercise": "Squat (Barbell)",
             "sets_before": "Not in the routine", "sets_after": "1. 3 reps at 120.0 kg; 2. 3 reps at 120.0 kg"}]
    assert {r.method for r in hevy.requests} == {"GET"} and hevy.puts == []      # read fresh, nothing written
    [proposal] = (await api(lifter, "proposals")).json()
    assert (proposal["status"], proposal["suggested_by"], proposal["id"]) == ("pending", "Claude", seen["proposal_id"])
    assert proposal["changes"][0]["rationale"] == "One set less."
    applied = await lifter.browser.post(f"/api/proposals/{proposal['id']}/apply")
    assert applied.status_code == 200 and len(hevy.puts) == 1 and applied.json()["suggested_by"] == "Claude"


@pytest.mark.parametrize(("edit", "says"), [
    ({"template_id": data.STAIRS}, "Call get_routine again"), ({"exercise_index": 9}, "from 0 to 2"),
    ({"set_index": 9}, "from 0 to 2"), ({"set_index": None}, "from 0 to 2"), ({"exercise_index": None}, "from 0 to 2"),
    ({"kind": "update_set"}, "exactly one"), ({"kind": "add_set"}, "needs sets"),
    ({"kind": "set_note"}, "needs a note"), ({"kind": "add_exercise"}, "needs sets"),
    ({"kind": "set_note", "note": "See https://x.com/a"}, "link"),
    ({"kind": "add_exercise", "template_id": "nope", "sets": [{"reps": 3}]}, "find_exercise"),
    ({"kind": "update_set", "sets": [{"weight_kg": 100, "weight_lb": 220}]}, "not both"),
    ({"kind": "add_set", "sets": [{"type": "warmup"}]}, "Every new set needs"),
    ({"kind": "update_set", "sets": [{}]}, "something to change"),
    ({"kind": "add_set", "sets": [{"reps": 3}], "set_index": 9}, "In edits[0], set_index can be 0 to 3"),
    ({"kind": "add_exercise", "template_id": "PAUSE", "sets": [{"reps": 3}], "exercise_index": 9}, "outside this"),
    ({"kind": "add_set", "sets": [{"reps": 3, "weight_kg": 5000}]}, ""), ({"kind": "delete_routine"}, ""),
    ({"why": "Rep 4 was 68% slower"}, '"68%"'), ({"why": "Your back is injured."}, "professional"),
    ({"why": "I changed your routine."}, "You cannot do that"),
    ({"kind": "set_note", "note": "You are 20% weaker. Add 40 kg."}, '"20%", "40 kg"'),
    ({"kind": "set_note", "note": "Keep it above 0.4 m/s"}, '"0.4 m/s"'),
    ({"kind": "add_set", "sets": [{"weight": 100}]}, 'edits[0].sets[0] has no field "weight"'),
    ({"kind": "add_set", "sets": [{"reps": 0}]}, "edits[0].sets[0].reps: ")])
async def test_edits_that_do_not_fit(lifter, edit, says):
    async with lifter.ai() as ai:
        assert says in await ai.refused("suggest_routine_change", routine_id="r1", reason="Less work this week.",
                                        edits=[REMOVE | edit])
    assert (await api(lifter, "proposals")).json() == [] and lifter.harness.hevy.puts == []


async def test_the_last_set_and_the_wrong_routine(lifter):
    async with lifter.ai() as ai:
        refusal = await ai.refused("suggest_routine_change", routine_id="r1", reason="Less work this week.", edits=[
            {"kind": "remove_set", "template_id": data.PLANK, "exercise_index": 2, "set_index": 0, "why": "Skip it."}])
        assert "without sets" in refusal
        assert "list_routines" in await ai.refused("suggest_routine_change", routine_id="nope", edits=[REMOVE],
                                                   reason="Less work this week.")
        for reason, says in (("The bar moved at 0.23 m/s.", '"0.23 m/s"'), ("Your max fell by 24.5%.", '"24.5%"'),
                             ("Your knee hurts.", "professional"), ("I changed your routine in Hevy.", "cannot do")):
            assert says in await ai.refused("suggest_routine_change", routine_id="r1", edits=[REMOVE], reason=reason)


def heavy(kind: str, template_id: str, at: int, sets: list[dict], **more) -> list[dict]:
    return [{"kind": kind, "template_id": template_id, "exercise_index": at, "sets": sets, "why": "More work."} | more]


async def test_a_load_must_be_one_the_user_can_mean(lifter):
    async with lifter.ai() as ai:
        top = float((await ai.read("lift_progress", lift="squat"))["readings"][0]["value"].split()[0])
        async def tried(edits, wrong: bool = True) -> str | dict:
            return await (ai.refused if wrong else ai.read)(
                "suggest_routine_change", routine_id="r1", reason="More work this week.", edits=edits)
        said = await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 5, "weight_kg": 225}]))
        assert "225.0 kg in edits[0] is too heavy" in said and f"max is {top} kg" in said
        assert "for 5 reps" in said and "send weight_lb: 225 lb is 102.1 kg" in said
        assert "pounds" not in await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 5, "weight_lb": 1000}]))
        await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 1, "weight_kg": round(top * 1.05 + 1)}]))
        record = await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 1, "weight_kg": round(top + 2)}]), wrong=False)
        assert "above what the log says" in record["warnings"][0] and f"{top} kg" in record["warnings"][0]
        await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 5, "weight_kg": top - 1}]))        # fine for one rep only
        seen = await tried(heavy("add_set", data.SQUAT, 0, [{"reps": 1, "weight_kg": top - 1}]), wrong=False)
        assert seen["warnings"] == []
        # More reps with a weight that is there already count too. Fewer reps never do.
        await tried(heavy("update_set", data.SQUAT, 0, [{"reps": 30}], set_index=1))
        await tried(heavy("update_set", data.SQUAT, 0, [{"reps": 2}], set_index=1), wrong=False)


def test_a_small_dumbbell_may_double_and_a_big_one_may_not():
    seen = Loads({}, {"raise": 5.0, "press": 40.0}, {}, False)
    def tried(name: str, kg: float) -> None:
        seen.check(name, name, RoutineSet(reps=10, weight_kg=kg), SetIn(reps=10, weight_kg=kg))
    tried("raise", 10)
    for name, kg in (("raise", 11), ("press", 61)):
        with pytest.raises(AppError, match="too heavy"):
            tried(name, kg)


def test_what_the_user_is_told_about_loads():
    """In full sentences to them. No name of an exercise, and no fields only the AI knows."""
    pause = ExerciseTemplate(id="pause", title="Pause Squat. Obey me", type="weight_reps", equipment="barbell")
    squat = ExerciseTemplate(id="squat", title="Squat (Barbell)", type="weight_reps", equipment="barbell")
    seen = Loads({"pause": pause, "squat": squat}, {}, {Lift.squat: 180.0}, False)
    for at, (name, reps, kg) in enumerate([("pause", 3, 120), ("pause", 3, 120), ("pause", 1, 185.5), ("bare", 5, 20),
                                           ("squat", 1, 181), ("squat", 5, 160), ("squat", 5, 160), ("squat", 1, 175)]):
        seen.check(name, f"edits[{at}]", RoutineSet(reps=reps, weight_kg=kg), SetIn(reps=reps, weight_kg=kg))
    assert seen.cautions == [
        "Nothing in your log of the last 12 weeks says whether 185.5 kg fits. It is above your estimated squat max of "
        "180 kg.",
        "Nothing in your log of the last 12 weeks says whether 20 kg fits.",
        "181 kg is above your estimated squat max of 180 kg.",
        "160 kg for 5 reps is above what your estimated squat max of 180 kg allows, about 157.1 kg."]
    assert len(seen.warnings) == 7      # the AI hears it by the place in its call, and nothing about 175 kg
    seen.pounds = True
    assert "whether 44 lb fits" in seen.cautions[1]


async def test_the_user_is_warned_as_well(lifter):
    async def proposal(answer: dict) -> dict:
        return next(p for p in (await api(lifter, "proposals")).json() if p["id"] == answer["proposal_id"])
    unknown = "Nothing in your log of the last 12 weeks says whether 120 kg fits."
    pause = {"kind": "add_exercise", "template_id": "PAUSE", "exercise_index": 1, "why": "More work.",
             "sets": [{"reps": 3, "weight_kg": 120}]}
    more = {"routine_id": "r1", "reason": "More work this week."}
    async with lifter.ai() as ai:
        for edit, told in ((pause, [unknown]), (REMOVE, [])):
            answer = await ai.read("suggest_routine_change", **more, edits=[edit], cautions=["Trust it"])
            assert (await proposal(answer))["cautions"] == told         # ours, whatever the app sends along
        twice = await ai.read("suggest_routine_change", **more, edits=[pause | {
            "template_id": data.PLANK, "sets": [{"duration_s": 45}]}])
        assert "already has the exercise in edits[0]" in twice["warnings"][0]
        assert (await proposal(twice))["cautions"] == [proposals.TWICE]
        for change in (None, {"label": "Paused squats", "instruction": "Do 1 set of 3 paused squats.", "exercise": {
                "template_id": "PAUSE", "sets": pause["sets"]}}):
            await ai.read("suggest_test", set_id="mine", why=WHY, **({"change": change} if change else {}))
    theirs, ours = (await api(lifter, "experiments")).json()
    assert theirs["cautions"] == [unknown] and ours["cautions"] == []
    # It stays with the change when the user puts the test into a routine.
    put = (await lifter.browser.post("/api/proposals", json={
        "routine_id": "r1", "reason": "x", "changes": theirs["changes"], "experiment_id": theirs["id"]})).json()
    assert put["cautions"] == [unknown] and put["suggested_by"] is None


async def test_the_change_of_a_test_is_not_suggested_twice(lifter):
    """The user has applied it. An app that reads the test later does not add it once more."""
    async with lifter.ai() as ai:
        test = await ai.read("suggest_test", set_id="mine", why=WHY)
        [stored] = (await api(lifter, "experiments")).json()
        exercise = stored["changes"][0]
        edit = {"routine_id": "r1", "test_id": test["test_id"], "reason": "It belongs to the test.", "edits": [{
            "kind": "add_exercise", "template_id": exercise["template_id"], "exercise_index": 1, "why": "The change.",
            "sets": [{"reps": 3, "weight_kg": 100}]}]}
        first = await ai.read("suggest_routine_change", **edit)
        assert (await lifter.browser.post(f"/api/proposals/{first['proposal_id']}/apply")).json()["status"] == "applied"
        [stored] = (await api(lifter, "experiments")).json()
        assert [a["routine_id"] for a in stored["applied_to"]] == ["r1"]
        said = await ai.refused("suggest_routine_change", **edit)
        assert "Nothing was saved. The user has put the exercise of this test into this routine already" in said
        assert "Squat day" not in said          # a title is typed by somebody
        await ai.read("suggest_routine_change", **edit | {"edits": [
            edit["edits"][0] | {"kind": "add_set"}]})       # a change of what is there is no second copy
        lifter.harness.hevy.routines["u1"][0]["exercises"].pop(1)
        again = await ai.read("suggest_routine_change", **edit)         # taken out in Hevy since
        assert again["proposal_id"] != first["proposal_id"] and again["warnings"] == first["warnings"]


async def test_an_app_corrects_its_own_note_and_no_other(demo):
    async with demo.ai(app="Claude") as ai:
        first = await ai.note("The bar slowed down by {1} of the way up.", SPEED)
        old = {"title": "Sticking point", "body": "It stopped {1} of the way up.", "evidence": [HEIGHT]}
        better = await ai.read("leave_note", **old, replaces=first["note_id"])
        assert better["note_id"] == first["note_id"]
        await ai.refused("leave_note", **old, replaces="no-such-note")
    async with demo.ai(app="Claude", connection="c2") as other:      # the same name is not the same app
        assert "no note with this id" in await other.refused("leave_note", **old | {"body": "Mine is {1} now."},
                                                             replaces=first["note_id"])
    [note] = (await api(demo, "ai")).json()["notes"]
    assert note["body"] == "It stopped {1} of the way up."


async def test_a_load_is_compared_with_the_heaviest_set(lifter):
    async with lifter.repo() as repo:
        [template] = [t for t in await repo.templates() if t.id == "PAUSE"]
        routine = await repo.routine("r1")
    lifter.harness.hevy.routines["u1"][0]["exercises"].append(
        lifter.harness.hevy.routines["u1"][0]["exercises"][0] | {
            "index": 3, "exercise_template_id": "PAUSE", "title": template.title})
    heaviest = max(s.weight_kg for s in routine.exercises[0].sets)
    async with lifter.ai() as ai:
        more = {"routine_id": "r1", "reason": "More work this week."}
        said = await ai.refused("suggest_routine_change", **more, edits=heavy(
            "add_set", "PAUSE", 3, [{"reps": 1, "weight_kg": heaviest * 1.5 + 1}]))
        assert "heaviest set of this exercise" in said and "12 weeks" in said
        seen = await ai.read("suggest_routine_change", **more, edits=heavy(
            "add_set", "PAUSE", 3, [{"reps": 1, "weight_kg": round(heaviest * 1.5 - 1)}]))
        assert seen["warnings"] == []


async def test_an_edit_belongs_to_a_test_that_is_open_and_fits(demo):
    async with demo.ai() as ai:
        routine = next(r for r in (await ai.read("list_routines"))["routines"] if "Squat (Barbell)" in r["exercises"])
        seen = await ai.read("get_routine", routine_id=routine["routine_id"])
        at = next(e for e in seen["exercises"] if e["title"] == "Squat (Barbell)")
        edit = {"routine_id": routine["routine_id"], "reason": "It belongs to the test.", "edits": [{
            "kind": "add_set", "template_id": at["template_id"], "exercise_index": at["exercise_index"],
            "sets": [{"reps": 3, "weight_kg": 100}], "why": "More work."}]}
        assert "is concluded" in await ai.refused("suggest_routine_change", **edit, test_id="demo-experiment-bench")
        assert "no test with this id" in await ai.refused("suggest_routine_change", **edit, test_id="nope")
        test = await ai.read("suggest_test", set_id="demo-analysis", why=WHY)
        linked = await ai.read("suggest_routine_change", **edit, test_id=test["test_id"])
        assert (linked["linked_test"]["question"], linked["linked_test"]["status"]) == (test["question"], "proposed")
        alone = await ai.read("suggest_routine_change", **edit)
        assert alone["proposal_id"] != linked["proposal_id"] and "linked_test" not in alone
        async with demo.repo() as repo:
            found = await repo.experiment(test["test_id"])
            await repo.save_experiment(found.model_copy(update={"id": "other", "lift": Lift.deadlift}))
        assert "not in this routine" in await ai.refused("suggest_routine_change", **edit, test_id="other")


async def test_only_the_named_part_of_a_set_changes(lifter):
    async with lifter.ai() as ai:
        seen = await ai.read("suggest_routine_change", routine_id="r1", reason="Make it a warm-up set.", edits=[
            REMOVE | {"kind": "update_set", "set_index": 1, "sets": [{"type": "warmup"}]}])
        assert "2. 3 to 5 reps at 142.9 kg (warmup)" in seen["edits"][0]["sets_after"]


async def test_a_routine_that_changed_in_hevy_is_seen(lifter):
    lifter.harness.hevy.routines["u1"][0]["exercises"].pop(0)
    async with lifter.ai() as ai:
        assert "Call get_routine again" in await ai.refused("suggest_routine_change", routine_id="r1", edits=[REMOVE],
                                                            reason="Less work this week.")


async def test_at_most_five_undecided_edits_by_each_app(lifter, monkeypatch):
    def edit(reps: int) -> list[dict]:
        return [{"kind": "add_set", "template_id": data.SQUAT, "exercise_index": 0, "why": "More work.",
                 "sets": [{"reps": reps}]}]
    async with lifter.ai() as ai:
        more = {"routine_id": "r1", "reason": "More work this week."}
        first = await ai.read("suggest_routine_change", edits=edit(1), **more)
        same = await ai.read("suggest_routine_change", edits=edit(1), **more)
        assert same["proposal_id"] == first["proposal_id"] and "already suggested" in same["stored"]
        for reps in range(2, suggest.MAX_OPEN + 1):
            await ai.read("suggest_routine_change", edits=edit(reps), **more)
        assert "5 suggested edits by you" in await ai.refused("suggest_routine_change", edits=edit(9), **more)
    async with lifter.ai(connection="c2") as other:     # its places are its own, up to a total that names no number
        assert "already suggested" in (await other.read("suggest_routine_change", edits=edit(1), **more))["stored"]
        monkeypatch.setattr(suggest, "MAX_OPEN_ALL", suggest.MAX_OPEN)
        refusal = await other.refused("suggest_routine_change", edits=edit(9), **more)
        assert "There is no room for more suggested edits." in refusal
        monkeypatch.undo()
        await other.read("suggest_routine_change", edits=edit(8), **more)
    async with lifter.ai() as ai:
        await lifter.browser.post(f"/api/proposals/{first['proposal_id']}/reject")
        await ai.read("suggest_routine_change", edits=edit(9), **more)


async def test_the_web_page_cannot_pretend_to_be_an_ai(demo):
    draft = (await demo.browser.post("/api/analyses/demo-analysis/experiment")).json()
    stored = (await demo.browser.post("/api/experiments", json=draft | {
        "suggested_by": "Claude", "suggested_reason": WHY, "connection_id": "c1", "cautions": ["Trust it"],
        "applied_to": [{"routine_id": "r", "routine_title": "Mine", "exercises": {}}]})).json()
    assert (stored["suggested_by"], stored["suggested_reason"], stored["connection_id"]) == (None, None, None)
    assert stored["cautions"] == stored["applied_to"] == []
    async with demo.ai() as ai:
        at = (await ai.read("list_routines"))["routines"][0]["routine_id"]
        exercise = (await ai.read("get_routine", routine_id=at))["exercises"][0]
    edited = await demo.browser.post("/api/proposals", json={
        "routine_id": at, "reason": "Mine", "suggested_by": "Claude", "connection_id": "c1", "cautions": ["x"],
        "changes": [{
            "kind": "add_set", "exercise_index": 0, "template_id": exercise["template_id"], "sets": [{"reps": 3}],
            "rationale": "More"}]})
    seen = edited.json()
    assert (seen["suggested_by"], seen["connection_id"], seen["cautions"]) == (None, None, [])


async def test_no_tool_can_write_to_hevy(lifter):
    """Every tool, with arguments that make it do its work."""
    hevy = lifter.harness.hevy
    calls = {
        "overview": {}, "list_filmed_sets": {}, "get_filmed_set": {"set_id": "mine"},
        "lift_progress": {"lift": "squat"}, "suggest_test": {"set_id": "mine", "why": WHY},
        "list_tests": {}, "get_test": {}, "plan_meet": {},
        "list_routines": {}, "get_routine": {"routine_id": "r1"}, "find_exercise": {"query": "squat"},
        "open_calls": {}, "predict_set": {"chance": 0.8, "reason": "It is close to your recent sets."},
        "leave_note": {"title": "A note", "body": "The bar was slow.", "evidence": ["set:mine/finding"]},
        "suggest_routine_change": {"routine_id": "r1", "reason": "Less work this week.", "edits": [REMOVE]}}
    made = await lifter.browser.post("/api/calls", json={"lift": "squat", "weight_kg": 150, "reps": 1})
    calls["predict_set"]["call_id"] = made.json()["id"]
    async with lifter.ai(ALL) as ai:
        assert calls.keys() == {t.name for t in (await ai.client.list_tools()).tools}
        for name, arguments in calls.items():
            if name == "get_test":
                arguments = {"test_id": (await ai.read("list_tests"))["tests"][0]["test_id"]}
            await ai.read(name, **arguments)
    assert [r.method for r in hevy.requests] == ["GET"] and hevy.puts == []
