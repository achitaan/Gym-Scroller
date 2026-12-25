"""Calling a set: the AI gives its own number once, and learns nobody else's."""
from __future__ import annotations

import json

import pytest

from .conftest import FILM

REASON = "It is a little above the recent sets, and rep 3 was slow last time."


@pytest.fixture
async def call_id(lifter):
    made = await lifter.browser.post("/api/calls", json={"lift": "squat", "weight_kg": 162.5, "reps": 3})
    assert made.status_code == 200, made.text
    return made.json()["id"]


async def board(lifter) -> dict:
    return (await lifter.browser.get("/api/calls")).json()


async def test_a_number_is_given_once_and_shown_to_nobody_first(lifter, call_id):
    async with lifter.ai() as ai:
        [seen] = (await ai.read("open_calls"))["calls"]
        assert seen["set"] == "squat, 162.5 kg for 3 reps" and "your_number" not in seen
        assert "Do not tell them yours" in seen["say"] and "not given a number yet" in seen["say"]
        assert (await ai.read("overview"))["calls_without_your_number"] == [seen]
        placed = await ai.read("predict_set", call_id=call_id, chance=0.37, reason=REASON)
        assert placed["your_number"] == "37%" and "Do not tell them yours" in placed["say"]
        assert "cannot be changed" in await ai.refused("predict_set", call_id=call_id, chance=0.5, reason=REASON)
        assert (await ai.read("overview"))["calls_without_your_number"] == []
    hidden = json.dumps(await board(lifter))
    assert "0.37" not in hidden and "a little above" not in hidden and "Claude" in hidden
    after = (await lifter.browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.61})).json()
    assert {g["caller"]["name"]: (g["p_make"], g["reason"]) for g in after["guesses"]}["Claude"] == (0.37, REASON)


async def test_the_ai_never_learns_the_other_numbers(lifter, call_id):
    async with lifter.repo() as repo:
        record = await repo.call(call_id)
        assert record.guesses, "the app must have a number of its own for this test to mean anything"
        ours = record.guesses[0].model_copy(update={"p_make": 0.4321})
        await repo.save_call(record.model_copy(update={"guesses": [ours]}))
    given = await lifter.browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.62})
    assert given.status_code == 200
    async with lifter.ai() as ai:
        [seen] = (await ai.read("open_calls"))["calls"]
        assert "they may hear yours" in seen["say"]
        placed = await ai.read("predict_set", call_id=call_id, chance=0.55, reason=REASON)
        assert "Theirs and the app's are not shown to you" in placed["say"]
        await ai.read("overview")
        await ai.refused("predict_set", call_id=call_id, chance=0.5, reason=REASON)
        wire = "".join(ai.wire)
        assert not [n for n in ("0.62", "62%", "0.43", "43%", ours.reason or "0.43") if n in wire]


@pytest.mark.parametrize(("change", "says"), [
    ({"reason": "You will make it, 90% sure."}, '"90%"'), ({"reason": "I say nine in ten."}, "nine in ten"),
    ({"reason": "Your knee pain is back."}, "professional"),
    ({"reason": "I changed your routine for it."}, "You cannot do that"),
    ({"chance": 1.0}, "chance: "), ({"chance": 0}, "chance: "), ({"call_id": "nope"}, "")])
async def test_calls_that_are_refused(lifter, call_id, change, says):
    async with lifter.ai() as ai:
        said = await ai.refused("predict_set", **{"call_id": call_id, "chance": 0.5, "reason": REASON} | change)
        assert says in said
        assert (await ai.read("open_calls"))["calls"][0].get("your_number") is None


async def test_a_dropped_call_takes_no_number(lifter, call_id):
    await lifter.browser.post(f"/api/calls/{call_id}/drop")
    async with lifter.ai() as ai:
        empty = await ai.read("open_calls")
        assert empty["calls"] == [] and "makes one" in empty["note"]
        assert "closed" in await ai.refused("predict_set", call_id=call_id, chance=0.5, reason=REASON)


async def test_calls_need_the_training_scope(lifter, call_id):
    async with lifter.ai(FILM) as ai:
        assert "not shared with you" in await ai.refused("open_calls")
        assert "not shared with you" in await ai.refused("predict_set", call_id=call_id, chance=0.5, reason=REASON)
        assert "calls_without_your_number" not in await ai.read("overview")
        assert "162.5" not in "".join(ai.wire)
