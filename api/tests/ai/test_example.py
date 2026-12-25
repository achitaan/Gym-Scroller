"""The example set. Every account can open it, and nothing about the user may rest on it."""
import json

import pytest

from .conftest import ALL, FILM

EXAMPLE = "set:example"
WHY = "The bar stopped at the same height in every rep."


@pytest.fixture
async def newcomer(lifter):
    """Signed in with Hevy, nothing filmed."""
    async with lifter.repo() as repo:
        await repo.delete_analysis("mine")
    return lifter


async def test_an_account_without_films_can_open_the_example(newcomer):
    seen = (await newcomer.browser.get("/api/analyses/example")).json()
    assert seen["is_demo"] and seen["load_kg"] == 160 and seen["linked_workout_id"] is None
    assert '"hevy"' not in json.dumps(seen["failure"])
    assert (await newcomer.browser.get("/api/analyses")).json() == []       # it is not theirs
    refused = await newcomer.browser.post("/api/analyses/example/experiment")
    assert refused.status_code == 422 and "synthetic lifter" in refused.json()["message"]
    assert (await newcomer.browser.delete("/api/analyses/example")).status_code == 404
    assert "synthetic" not in str((await newcomer.browser.get("/api/coach")).json()).lower()


@pytest.mark.parametrize("scopes", [FILM, ALL])
async def test_an_ai_is_offered_the_example_as_what_it_is(newcomer, scopes):
    async with newcomer.ai(scopes) as ai:
        for seen in ((await ai.read("overview"))["nothing_filmed"], (await ai.read("list_filmed_sets"))["note"]):
            assert "set_id example" in seen and "not the user" in seen
        seen = await ai.read("get_filmed_set", set_id="example")
        assert "Not the user" in seen["synthetic"] and seen["open_in_app"].endswith("/film/example")
        note = await ai.read("leave_note", title="Slow from the start", body="The last rep moved at {1} on average.",
                             evidence=[f"{EXAMPLE}/rep:4/mean_velocity"])
        assert note["reads_as"].startswith("The last rep moved at 0.15 m/s")
        assert "synthetic lifter" in await ai.refused("suggest_test", set_id="example", why=WHY)
    [stored] = (await newcomer.browser.get("/api/ai")).json()["notes"]
    assert stored["analysis_id"] == "example" and stored["is_demo"]


async def test_its_figures_do_not_stand_next_to_the_users(lifter):
    async with lifter.ai(ALL) as ai:
        assert "nothing_filmed" not in await ai.read("overview")
        assert "synthetic" not in await ai.read("get_filmed_set", set_id="mine")
        lift = next(r["ref"] for r in (await ai.read("lift_progress", lift="squat"))["readings"])
        rep = f"{EXAMPLE}/rep:4/mean_velocity"
        mine = "set:mine/rep:1/mean_velocity"
        for more in ({"evidence": [rep, mine]}, {"evidence": [rep, lift]}, {"evidence": [rep], "set_id": "mine"},
                     *({"evidence": [mine], "set_id": way} for way in ("example", " set:example ", "example/rep:4"))):
            assert "synthetic lifter" in await ai.refused("leave_note", title="Two sets", body="It was {1}.", **more)
