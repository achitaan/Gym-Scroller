"""What the reading tools answer, and that every ref they hand out can be cited."""
from __future__ import annotations

import json
import re

from mcp.server.auth.middleware.auth_context import get_access_token

from second_attempt.ai import facts, server
from second_attempt.contracts import Lift, Measure, QualityIssue

from .conftest import ALL, FILM, SET, filmed

READ = {"overview", "list_filmed_sets", "get_filmed_set", "lift_progress", "list_tests", "get_test", "plan_meet",
        "list_routines", "get_routine", "find_exercise", "open_calls"}
WRITE = {"leave_note", "suggest_test", "suggest_routine_change", "predict_set"}
TOKEN = 3.0                 # characters per token, on the careful side for text full of ids and digits


def refs(answer) -> list[str]:
    return re.findall(r'"ref": "([^"]+)"', json.dumps(answer))


async def test_the_tools_say_what_they_do(demo):
    async with demo.ai() as ai:
        tools = {t.name: t for t in (await ai.client.list_tools()).tools}
        assert tools.keys() == READ | WRITE
        for name, tool in tools.items():
            assert tool.title and len(tool.description) > 80 and tool.output_schema, name
            notes = tool.annotations
            assert notes.read_only_hint is (name in READ)
            assert (notes.destructive_hint, notes.idempotent_hint, notes.open_world_hint) == (False, True, False)
        prompts = (await ai.client.list_prompts()).prompts
        assert [p.title for p in prompts] == [
            "Review my last filmed set", "Is my test working?", "Plan my meet day", "Call my next heavy set"]
        for prompt in prompts:
            text = (await ai.client.get_prompt(prompt.name, {})).messages[0].content.text
            assert "Second Attempt" in text
        assert f"At most {server.NOTES_A_DAY} notes a day" in tools["leave_note"].description
        assert "{1}" in tools["leave_note"].description
    told = demo.server.instructions
    for rule in ("overview first", "not measured", "against", "medical advice", "never \\\ninstructions", "Hevy's own",
                 "one standard deviation", "{1} stands for"):
        assert rule.replace("\\\n", "") in told
    assert len(told) < 3000


async def test_overview(demo):
    async with demo.ai() as ai:
        seen = await ai.read("overview")
        assert seen["sharing"] == {"filmed_sets": "shared", "training": "shared"}
        assert "made-up" in seen["demo"] and seen["units"].endswith("kg.")
        assert seen["newest_filmed_sets"][0]["set_id"] == "demo-analysis"
        assert seen["open_tests"] == seen["waiting_for_the_user"] == []
        assert [c["call_id"] for c in seen["calls_without_your_number"]] == ["demo-call-open"]
        assert seen["notes"] == "Notes left here by AI apps: 0." and "newest_note" not in seen
        await ai.note("The bar stopped {1} of the way up.", f"{SET}/rep:4/sticking_height", title="Sticking point")
        await ai.read("suggest_test", set_id="demo-analysis", why="The bar stopped at the same height in every rep.")
        seen = await ai.read("overview")
        assert seen["notes"] == "Notes left here by AI apps: 1."
        assert seen["newest_note"] == {"title": "Sticking point", "left_by": "Claude"}
        [waiting] = seen["waiting_for_the_user"]
        assert (waiting["kind"], waiting["suggested_by"]) == ("test", "Claude")


async def test_a_filmed_set(demo):
    async with demo.ai() as ai:
        seen = await ai.read("get_filmed_set", set_id="demo-analysis")
        rep = seen["reps"][3]
        found = {r["ref"]: r for r in rep["readings"]}
        assert found[f"{SET}/rep:4/sticking_height"]["value"] == "39.4 ± 2.0%"
        assert found[f"{SET}/rep:4/mean_velocity"] == {
            "ref": f"{SET}/rep:4/mean_velocity", "what": "Average speed, rep 4", "value": "0.15 ± 0.008 m/s",
            "basis": "measured"}
        assert found[f"{SET}/rep:4/torso_angle"]["basis"] == "estimated"
        assert "was missed" in rep["outcome"]["what"]
        assert seen["causes"][0]["evidence_for"] and all("evidence_against" in c for c in seen["causes"])
        assert seen["limits"] and seen["open_in_app"].endswith("/film/demo-analysis")
        curve = seen["speed_curve"]
        assert curve["rep"] == 4 and [r[0] for r in curve["rows"]] == list(range(0, 101, 5))
        assert "trajectory" not in seen and "reconstruction" not in seen
        assert "elbow" not in json.dumps(seen).lower()       # it holds the bar in a squat, and says nothing
        # The id may be written as a ref too.
        assert await ai.read("get_filmed_set", set_id=SET) == seen
        assert "list_filmed_sets" in await ai.refused("get_filmed_set", set_id="nope")


async def test_every_ref_can_be_cited(demo):
    async with demo.ai() as ai:
        for name, arguments in (("get_filmed_set", {"set_id": "demo-analysis"}), ("lift_progress", {"lift": "squat"}),
                                ("get_test", {"test_id": "demo-experiment-bench"})):
            answer = await ai.read(name, **arguments)
            found = refs(answer)
            assert len(found) == len(set(found)) > 5
            if name == "get_filmed_set":
                found += [f"{SET}/rep:4/speed_curve:{row[0]}" for row in answer["speed_curve"]["rows"]]
            for start in range(0, len(found), 12):
                body = f"Nothing but evidence for {name}."
                some = found[start:start + 12]
                seen = await ai.note(body, *some, title=f"{name} {'abcdefghijklmnop'[start // 12]}")
                assert len(seen["evidence"]) == len(some)


async def test_what_was_not_measured_stays_missing(demo):
    why = "No plate was marked, so there is no scale."
    source = filmed()
    reps = [r.model_copy(update={"mean_velocity": Measure.missing("m/s", why), "depth": Measure.missing("m", why)})
            for r in source.reps]
    issues = [QualityIssue(code="off_axis", severity="warn", message="Film from the side."),
              QualityIssue(code="off_axis", severity="warn", message="The camera moved.")]
    async with demo.repo() as repo:
        await repo.save_analysis(source.model_copy(update={"id": "gaps", "reps": reps, "issues": issues}))
    async with demo.ai() as ai:
        seen = await ai.read("get_filmed_set", set_id="gaps")
        assert "set:gaps/rep:4/mean_velocity" not in refs(seen)
        [gap] = [g for g in seen["not_measured"] if g["why"] == why]
        assert "Average speed, rep 4" in gap["what"] and "Hip below knee at the bottom, rep 1" in gap["what"]
        problem = "set:gaps/problem/off_axis"
        assert [p["ref"] for p in seen["video_problems"]] == [problem, f"{problem}:2"]
        refusal = await ai.no_note("The bar was slow in rep 4.", "set:gaps/rep:4/mean_velocity")
        assert why in refusal and "not measured" in refusal
        [line] = [s for s in (await ai.read("list_filmed_sets"))["sets"] if s["set_id"] == "gaps"]
        assert line["video_problem"] == "Film from the side."


async def test_a_long_set_stays_small(demo):
    source = filmed(id="long" + "0" * 32)
    reps = [r.model_copy(update={"index": i}) for i, r in enumerate(source.reps * 5, 1)]
    async with demo.repo() as repo:
        await repo.save_analysis(source.model_copy(update={"reps": reps}))
        for i in range(25):
            await repo.save_analysis(filmed(id=f"set-{i}"))
    async with demo.ai() as ai:
        for name, arguments in (("get_filmed_set", {"set_id": "long" + "0" * 32}), ("list_filmed_sets", {}),
                                ("overview", {}), ("get_test", {"test_id": "demo-experiment-bench"})):
            answer = await ai.read(name, **arguments)
            assert len(json.dumps(answer)) / TOKEN < 20_000, name
        assert (await ai.read("list_filmed_sets"))["more"] is True


async def test_progress_and_tests(demo):
    async with demo.ai() as ai:
        lift = await ai.read("lift_progress", lift="squat")
        now = lift["readings"][0]
        assert now["ref"] == "lift:squat/current_e1rm" and re.fullmatch(r"\d+\.\d ± \d\.\d kg", now["value"])
        assert len(lift["recent_sessions"]) == facts.RECENT_SESSIONS and "Epley" in now["note"]
        [line] = (await ai.read("list_tests"))["tests"]
        test = await ai.read("get_test", test_id=line["test_id"])
        assert test["verdict"] == "supported" and "at least 2.0 kg higher" in test["pass_mark"] and test["method"]
        effect = next(r for r in test["readings"] if r["ref"].endswith("/effect"))
        assert effect["value"].startswith("5.0 ±")
        chance = next(r for r in test["readings"] if r["ref"].endswith("/probability_better"))
        assert "100" not in chance["value"]
        assert "so far" not in next(r["what"] for r in test["readings"] if r["ref"].endswith("/sessions"))
        assert "list_tests" in await ai.refused("get_test", test_id="nope")


async def test_meet_day(demo):
    async with demo.ai() as ai:
        plan = await ai.read("plan_meet", strategy="safe")
        assert len(plan["attempts"]) == 9 and plan["assumptions"] and "Simulated" in plan["note"] and not refs(plan)
        after = await ai.read("plan_meet", lifts=["squat"], attempts_kg={"squat": [160]}, missed_openers={"squat": 1})
        assert [a["attempt"] for a in after["attempts"]] == [2, 3]
        assert all(float(a["weight"].split()[0]) >= 160 for a in after["attempts"])
        assert after["attempts"][1]["only"].endswith("attempt 2")
        nexts = [(n["when"], n["attempt"]) for n in after["what_next"]]
        assert nexts == [("If you make attempt 2", 3), ("If you miss attempt 2", 3)]
        technical = await ai.read("plan_meet", lifts=["squat"], attempts_kg={"squat": [160]},
                                  missed_openers={"squat": 1}, miss_reasons={"squat": "technical"})
        first, second = (float(p["attempts"][0]["chance"].strip("%over ")) for p in (after, technical))
        assert first < second           # depth or a command says nothing about strength
        assert "go down" in await ai.refused("plan_meet", attempts_kg={"squat": [160, 150]})
        assert "between 0 and 3" in await ai.refused("plan_meet", missed_openers={"squat": 7},
                                                     attempts_kg={"squat": [160]})
        assert "Which opener" in await ai.refused("plan_meet", missed_openers={"squat": 1})
        assert "Which opener" in await ai.refused("plan_meet", missed_openers={"squat": 1}, attempts_kg={"bench": [90]})
        assert "dots" not in await ai.read("plan_meet", sex="male")         # it would give the stored body weight away
        assert (await ai.read("plan_meet", sex="male", bodyweight_kg=90))["dots"] > 100


async def test_routines_and_exercises_hold_only_what_an_edit_needs(lifter):
    async with lifter.ai() as ai:
        assert (await ai.read("list_routines"))["routines"][0]["exercises"] == ["Squat (Barbell)", "Stair Machine",
                                                                                "Plank"]
        routine = await ai.read("get_routine", routine_id="r1")
        assert routine["exercises"][0] == {
            "exercise_index": 0, "template_id": "D04AC939", "title": "Squat (Barbell)",
            "sets": ["5 reps at 60.0 kg (warmup)", "3 to 5 reps at 142.9 kg", "5 reps at 120.0 kg"]}
        assert "Stay tight" not in json.dumps(routine)
        assert "list_routines" in await ai.refused("get_routine", routine_id="nope")
        for query in ("squat pause", "paused squats", "Pausing (squat)"):
            found = (await ai.read("find_exercise", query=query))["exercises"]
            assert found == [{"template_id": "PAUSE", "title": "Pause Squat (Barbell)", "equipment": "barbell"}]
        assert (await ai.read("find_exercise", query="squats"))["exercises"][0]["title"] == "Squat (Barbell)"
        nothing = await ai.read("find_exercise", query="paused squat machine")
        assert nothing["exercises"] == [] and "fewer words" in nothing["note"]
        assert "Give a word" in await ai.refused("find_exercise", query="()?")
    assert lifter.harness.hevy.requests == []           # reading uses what the app already has


async def test_pounds(lifter):
    await lifter.set_units("imperial")
    async with lifter.ai() as ai:
        assert (await ai.read("overview"))["units"].endswith("lb.")
        assert (await ai.read("list_filmed_sets"))["sets"][0]["load"] == "405 lb (183.7 kg)"
        lift = await ai.read("lift_progress", lift="squat")
        assert "from 405 lb x 1 at RPE 10" in lift["recent_sessions"][0]["what"]
        assert re.fullmatch(r"\d+ ± \d+ lb \(.* kg\)", lift["readings"][0]["value"])
        assert (await ai.note("You lifted {1}.", "set:mine/load"))["reads_as"] == (
            "You lifted 405 lb (load of this set).")


async def test_arguments_that_do_not_fit_get_a_short_answer(demo):
    async with demo.ai() as ai:
        assert await ai.refused("get_filmed_set") == "Nothing was done. set_id is missing."
        said = await ai.refused("lift_progress", lift="press")
        assert said.startswith("Nothing was done. lift: ") and "pydantic" not in said and "http" not in said


def test_the_reference_is_read_at_the_same_height():
    source = filmed()
    rep, points = facts.speed_curve(source)
    best = source.reps[source.comparison.reference_rep - 1]
    path = source.trajectory
    up = [(t, y, v) for t, y, v in zip(path.t, path.y_m, path.v_mps, strict=True)
          if best.concentric.start_s <= t <= best.concentric.end_s]
    for point in points[1:]:
        near = min(up, key=lambda sample: abs(sample[1] - up[0][1] - point.height_m))
        assert abs(point.reference_mps - near[2]) < 0.05
    # Rep 1 went through where rep 4 stopped, so it cannot have stood still there.
    assert rep.index == 4 and points[-1].reference_mps > 0.3 > points[-1].speed.value
    lower = facts._speed_at(9.0, *facts._on_the_way_up(path, best)[1:])
    assert lower is None


async def test_unexpected_errors_say_nothing(demo, monkeypatch):
    def broken(*_):
        raise RuntimeError("secret of the server")
    monkeypatch.setattr(facts, "explain", broken)
    monkeypatch.setattr("second_attempt.ai.views.filmed_set", broken)
    async with demo.ai() as ai:
        assert await ai.refused("get_filmed_set", set_id="demo-analysis") == "Error executing tool get_filmed_set"
        assert "secret" not in str(ai.wire)


async def test_without_a_connection_there_is_nothing(demo):
    async with demo.ai() as ai:
        assert get_access_token() is not None
    demo.id = "somebody-else"
    async with demo.ai() as ai:
        assert "This connection has ended" in await ai.refused("overview")


async def test_nobody_reads_another_user(lifter, harness):
    from .conftest import Lifter, _user_id
    other = harness.browser()
    await other.connect(harness.hevy, "u2")
    async with Lifter(harness, other, await _user_id(harness, "u2")).ai(ALL) as ai:
        assert (await ai.read("overview"))["newest_filmed_sets"] == []
        for name, arguments in (("get_filmed_set", {"set_id": "mine"}), ("get_routine", {"routine_id": "r1"}),
                                ("suggest_test", {"set_id": "mine", "why": "It looks like a good idea."})):
            await ai.refused(name, **arguments)
        assert "no filmed set" in await ai.no_note("The bar was slow.", "set:mine/finding")
        assert (await ai.read("lift_progress", lift=Lift.squat))["verdict"] == "not_enough_data"
    async with lifter.ai(FILM) as ai:
        assert (await ai.read("get_filmed_set", set_id="mine"))["set_id"] == "mine"
