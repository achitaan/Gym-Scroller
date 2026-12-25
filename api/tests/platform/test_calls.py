"""Calls over HTTP: what is hidden, until when, and that nobody can predict what already happened."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, insert, select

from second_attempt.contracts import Call, CallBoard, CallReplay, Lift
from second_attempt.errors import AppError
from second_attempt.routes import calls
from second_attempt.routes.deps import Context
from second_attempt.storage import Repo
from second_attempt.storage.models import AiClientRow, AiConnectionRow, CallRow, User

from ..fake_hevy import data

LB = 0.45359237
SET = {"lift": "squat", "weight_kg": 400 * LB, "reps": 1}
NUMBER_KEYS = ("p_make", "estimate", "needs_kg", "caution", "reason")


async def lifter(harness, name: str = "u1"):
    harness.hevy.workouts[name] = data.history(60, datetime.now(UTC), prefix=name)
    browser = harness.browser()
    await browser.connect(harness.hevy, name)
    assert (await browser.post("/api/sync")).status_code == 200
    return browser


async def log_squat(harness, browser, name: str, start: datetime, *sets) -> None:
    harness.hevy.save_workout(name, data.workout(f"new-{start.timestamp()}", start, [(data.SQUAT, list(sets))]))
    assert (await browser.post("/api/sync")).status_code == 200


async def age(harness, call_id: str, **back) -> None:
    """Moves a stored call into the past, numbers included, as if it had been made then."""
    async with harness.services.sessions() as db:
        row = await db.scalar(select(CallRow).where(CallRow.id == call_id))
        moved = {**row.doc, "guesses": [dict(g) for g in row.doc["guesses"]]}
        for item, key in [(moved, "created_at"), *((g, "given_at") for g in moved["guesses"])]:
            item[key] = (datetime.fromisoformat(item[key]) - timedelta(**back)).isoformat()
        row.doc = moved
        await db.commit()


class Coach:
    """The user's AI app, as its tools call it. ``client`` is its registration, ``returns_to`` where it signs in."""

    def __init__(self, harness, username: str, app_name: str = "Claude", kind: str = "claude",
                 returns_to: str = "claude.ai", client: str = "claude-1"):
        self.harness, self.username, self.client = harness, username, client
        self.shown = {"app_name": app_name, "kind": kind, "returns_to": returns_to}

    async def _run(self, use):
        async with self.harness.services.sessions() as db:
            user = await db.scalar(select(User).where(User.hevy_user_id == self.username))
            now, connection = datetime.now(UTC), f"{self.client}-{self.username}"
            await db.merge(AiClientRow(id=self.client, doc="", created_at=now))
            await db.merge(AiConnectionRow(id=connection, user_id=user.id, client_id=self.client, shares_training=True,
                                           created_at=now, **self.shown))
            await db.commit()
            return await use(Context(user, "", db, Repo(db, user.id), self.harness.services), connection)

    async def open_calls(self):
        return await self._run(calls.open_calls)

    async def call(self, call_id: str, p_make: float, reason: str = "Triples at 385 lb moved well."):
        return await self._run(lambda ctx, connection: calls.place_ai_call(ctx, call_id, p_make, reason, connection))


def chatgpt(harness) -> Coach:
    return Coach(harness, "u1", "ChatGPT", "chatgpt", "chatgpt.com", "chatgpt-1")


async def board(browser) -> CallBoard:
    return CallBoard.model_validate((await browser.get("/api/calls")).json())


async def stored(harness, call_id: str) -> dict:
    async with harness.services.sessions() as db:
        return await db.scalar(select(CallRow.doc).where(CallRow.id == call_id))


async def test_numbers_stay_hidden_until_you_have_given_yours(harness):
    browser = await lifter(harness)
    made = await browser.post("/api/calls", json=SET)
    assert made.status_code == 200, made.text
    call_id = made.json()["id"]
    app = (await stored(harness, call_id))["guesses"][0]
    await Coach(harness, "u1").call(call_id, 0.37)
    # The raw answers, so that a new field cannot leak unnoticed either.
    for answer in (made, *[await browser.get(p) for p in ("/api/calls", "/api/me/export")]):
        assert call_id in answer.text and str(app["needs_kg"]) not in answer.text and "0.37" not in answer.text
        assert str(app["estimate"]["value"]) not in answer.text and "Triples at 385" not in answer.text
    [waiting] = (await board(browser)).calls
    assert waiting.needs_your_number and waiting.guesses == [] and waiting.closest == []
    assert [(c.by, c.name) for c in waiting.called] == [("app", None), ("ai", "Claude")]
    raw = made.json()
    assert raw["guesses"] == [] and not any(key in made.text for key in NUMBER_KEYS)

    given = await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.85})
    shown = Call.model_validate(given.json())
    assert [(g.caller.by, g.p_make) for g in shown.guesses] == [("you", 0.85), ("app", app["p_make"]), ("ai", 0.37)]
    assert shown.guesses[1].estimate.value and shown.guesses[2].reason.startswith("Triples")
    again = await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.1})
    assert (again.status_code, again.json()["code"]) == (409, "already_called")
    assert "0.37" in (await browser.get("/api/me/export")).text


async def test_the_ai_never_sees_another_number(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    claude, other_app = Coach(harness, "u1"), chatgpt(harness)
    [first] = await claude.open_calls()
    assert set(first.model_dump()) == {"call_id", "lift", "weight_kg", "reps", "made_on", "open_until", "your_number",
                                       "lifter_has_a_number"}
    assert first.your_number is None and not first.lifter_has_a_number
    assert (await claude.call(call_id, 0.64)).your_number == 0.64
    await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.91})
    app = (await stored(harness, call_id))["guesses"][0]
    [other] = await other_app.open_calls()
    text = other.model_dump_json()
    assert other.your_number is None and other.lifter_has_a_number
    assert all(secret not in text for secret in ("0.64", "0.91", str(app["p_make"]), "Claude"))
    with pytest.raises(AppError) as refused:
        await claude.call(call_id, 0.2)
    assert refused.value.code == "already_called" and "0.91" not in refused.value.message
    for wrong in ((call_id, 1.0), (call_id, 0.0), (call_id, float("nan"))):
        with pytest.raises(AppError):
            await other_app.call(*wrong)
    with pytest.raises(AppError):
        await other_app.call(call_id, 0.5, "x" * 601)


async def test_the_next_workout_settles_it(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await Coach(harness, "u1").call(call_id, 0.7)
    await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.95})
    await age(harness, call_id, hours=5)
    start = datetime.now(UTC) - timedelta(hours=2)
    await log_squat(harness, browser, "u1", start, data.workout_set(0, round(400 * LB, 4), 0))
    board = CallBoard.model_validate((await browser.get("/api/calls")).json())
    [done] = board.calls
    assert (done.status, done.settled_on, done.settled_set.reps) == ("missed", start, 0)
    off = {(g.caller.by, g.caller.name): g.p_make for g in done.guesses}
    assert [(c.by, c.name) for c in done.closest] == [min(off, key=off.get)]
    assert {(d.a.by, d.b.by, d.calls, d.a_off) for d in board.duels} == {
        ("you", "app", 1, None), ("you", "ai", 1, None), ("app", "ai", 1, None)}
    for path, body in (("number", {"p_make": 0.5}), ("drop", None)):
        closed = await browser.post(f"/api/calls/{call_id}/{path}", json=body)
        assert closed.status_code == 409
    assert await Coach(harness, "u1").open_calls() == []


async def test_nobody_predicts_after_the_workout(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await age(harness, call_id, hours=5)
    # The set is done but not synced yet, so the server cannot know. The number is taken and turns out not to count.
    late = await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.99})
    assert late.status_code == 200
    await log_squat(harness, browser, "u1", datetime.now(UTC) - timedelta(hours=2),
                    data.workout_set(0, round(400 * LB, 4), 1))
    [done] = CallBoard.model_validate((await browser.get("/api/calls")).json()).calls
    assert done.status == "made" and {g.caller.by: g.counts for g in done.guesses} == {"you": False, "app": True}
    # Once it is synced, no more numbers are taken, from anybody.
    second = (await browser.post("/api/calls", json={**SET, "weight_kg": 390 * LB})).json()["id"]
    await age(harness, second, hours=5)
    with pytest.raises(AppError) as refused:
        await Coach(harness, "u1").call(second, 0.99)       # 400 lb made proves 390 lb
    assert refused.value.code == "call_closed"
    # And a call made while the workout was running is void.
    third = (await browser.post("/api/calls", json={**SET, "weight_kg": 380 * LB})).json()["id"]
    await age(harness, third, minutes=90)
    found = {c.id: c for c in CallBoard.model_validate((await browser.get("/api/calls")).json()).calls}
    assert found[third].status == "void" and "already begun" in found[third].note


async def test_calls_belong_to_one_lifter(harness):
    alice, bob = await lifter(harness, "alice"), await lifter(harness, "bob")
    call_id = (await alice.post("/api/calls", json=SET)).json()["id"]
    assert (await bob.get("/api/calls")).json()["calls"] == []
    assert (await bob.post(f"/api/calls/{call_id}/number", json={"p_make": 0.5})).status_code == 404
    assert (await bob.post(f"/api/calls/{call_id}/drop")).status_code == 404
    with pytest.raises(AppError) as unknown:
        await Coach(harness, "bob").call(call_id, 0.5)
    assert unknown.value.status == 404 and await Coach(harness, "bob").open_calls() == []
    assert (await harness.browser().get("/api/calls")).status_code == 401
    del alice.headers["X-CSRF-Token"]
    assert (await alice.post("/api/calls", json=SET)).json()["code"] == "csrf"


async def test_disconnecting_deletes_calls(harness):
    browser = await lifter(harness)
    await browser.post("/api/calls", json=SET)
    assert (await harness.row_counts())["calls"] == 1
    assert (await browser.post("/api/auth/disconnect")).status_code == 204
    assert (await harness.row_counts())["calls"] == 0


async def test_dropping_duplicates_and_limits(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    assert (await browser.post("/api/calls", json={**SET, "weight_kg": 181.5})).json()["code"] == "same_call"
    dropped = Call.model_validate((await browser.post(f"/api/calls/{call_id}/drop")).json())
    assert dropped.status == "void" and not dropped.needs_your_number
    again = Call.model_validate((await browser.post("/api/calls", json=SET)).json())
    assert again.id == call_id and again.status == "open"
    for reps in range(2, calls.MAX_OPEN + 1):
        assert (await browser.post("/api/calls", json={**SET, "reps": reps})).status_code == 200
    assert (await browser.post("/api/calls", json={**SET, "reps": 12})).json()["code"] == "too_many_calls"
    for wrong in ({**SET, "reps": 0}, {**SET, "weight_kg": 0}, {**SET, "lift": "curl"}):
        assert (await browser.post("/api/calls", json=wrong)).status_code == 422
    for wrong in (0, 1, 1.2, None):
        assert (await browser.post(f"/api/calls/{call_id}/number", json={"p_make": wrong})).status_code == 422


async def test_without_enough_data_the_app_stays_out(harness):
    browser = harness.browser()
    await browser.connect(harness.hevy, "new")
    await browser.post("/api/sync")
    call = Call.model_validate((await browser.post("/api/calls", json=SET)).json())
    assert call.called == [] and "cannot call this" in call.app_declines and call.needs_your_number
    assert CallReplay.model_validate((await browser.get("/api/calls/replay")).json()).sets == 0


async def test_two_numbers_at_the_same_moment_are_both_kept(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await asyncio.gather(browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.8}),
                         Coach(harness, "u1").call(call_id, 0.6), chatgpt(harness).call(call_id, 0.5))
    assert len((await stored(harness, call_id))["guesses"]) == 4


async def test_the_replay_is_there_right_after_the_first_sync(harness):
    browser = await lifter(harness)
    replay = CallReplay.model_validate((await browser.get("/api/calls/replay")).json())
    assert replay.sets > 20 and replay.made == replay.sets
    assert replay.bins == [] and "cannot show" in replay.reading       # nothing was missed, so nothing is claimed


async def test_the_demo_has_settled_calls_from_the_same_code(harness):
    browser = harness.browser()
    await browser.demo()
    board = CallBoard.model_validate((await browser.get("/api/calls")).json())
    done = board.calls[1:]              # the newest one is open, see the next test
    assert [c.status for c in done].count("missed") == 2 and len(done) == 8
    assert all(c.is_demo and c.status in ("made", "missed") and len(c.guesses) == 2 for c in done)
    assert {c.by for c in done[0].called} == {"you", "app"}      # no AI ever called these, so none is shown
    replayed = CallReplay.model_validate((await browser.get("/api/calls/replay")).json())
    called = {(c.lift, c.weight_kg, c.settled_on.date()): c for c in done}
    for miss in replayed.misses:
        [own] = [g for g in called[miss.lift, miss.weight_kg, miss.day].guesses if g.caller.by == "app"]
        assert own.p_make == miss.p_make
    [duel] = board.duels
    assert duel.calls == 8 and duel.a_off and duel.b_off


async def test_the_demo_has_one_open_call_that_waits_for_a_number(harness):
    browser = harness.browser()
    await browser.demo()
    answer = await browser.get("/api/calls")
    before = CallBoard.model_validate(answer.json())
    [waiting] = [c for c in before.calls if c.status == "open"]
    assert (waiting.lift, waiting.weight_kg, waiting.reps) == ("squat", 170, 1) and before.calls[0] == waiting
    assert waiting.needs_your_number and waiting.guesses == [] and waiting.is_demo
    assert timedelta(0) <= datetime.now(UTC) - waiting.created_at < timedelta(hours=1, minutes=1)
    assert [c.by for c in waiting.called] == ["app"]                    # and no AI, because none has called it
    [guess] = (await stored(harness, waiting.id))["guesses"]
    for text in (answer.text, (await browser.get("/api/me/export")).text):
        assert waiting.id in text and str(guess["estimate"]["value"]) not in text

    # The number is what the app says to anybody who calls this set, and the choice of set leaves both ways open.
    assert 0.45 <= guess["p_make"] <= 0.75
    assert (await browser.post(f"/api/calls/{waiting.id}/drop")).status_code == 200
    other = (await browser.post("/api/calls", json={"lift": "squat", "weight_kg": 169.7, "reps": 1})).json()["id"]
    assert other != waiting.id
    assert (await stored(harness, other))["guesses"][0]["estimate"] == guess["estimate"]


async def test_the_open_call_of_the_demo_is_not_scored_and_leaves_room(harness):
    browser = harness.browser()
    await browser.demo()
    before = await board(browser)
    assert before.no_number == {} and before.nothing_to_call is None
    given = Call.model_validate((await browser.post("/api/calls/demo-call-open/number", json={"p_make": 0.6})).json())
    assert given.status == "open" and [g.caller.by for g in given.guesses] == ["you", "app"] and given.closest == []
    assert (await board(browser)).duels == before.duels
    for reps in range(2, calls.MAX_OPEN + 1):
        assert (await browser.post("/api/calls", json={"lift": "squat", "weight_kg": 100, "reps": reps})).is_success
    full = await browser.post("/api/calls", json={"lift": "squat", "weight_kg": 100, "reps": 1})
    assert full.json()["code"] == "too_many_calls"


async def test_nobody_is_invited_to_call_a_lift_that_is_not_in_the_log(harness):
    curls = [data.workout(f"c{i}", datetime.now(UTC) - timedelta(days=2 + 3 * i),
                          [(data.PLANK, [data.workout_set(0, 20, 8)])]) for i in range(20)]
    harness.hevy.workouts["curls"] = curls
    browser = harness.browser()
    await browser.connect(harness.hevy, "curls")
    await browser.post("/api/sync")
    empty = await board(browser)
    assert empty.nothing_to_call == calls.calls.NOTHING_TO_CALL and empty.no_number.keys() == {*Lift}
    assert "squat, bench press or deadlift" in empty.nothing_to_call and "4 workouts" in empty.nothing_to_call

    # Three sessions are not enough, the fourth is. The board says beforehand what the call would say afterwards.
    for i in range(1, 5):
        await log_squat(harness, browser, "curls", datetime.now(UTC) - timedelta(days=7 * i),
                        data.workout_set(0, 140, 3, rpe=9))
        found = await board(browser)
        assert (found.nothing_to_call is None) == ("squat" not in found.no_number) == (i == 4)
        made = (await browser.post("/api/calls", json={"lift": "squat", "weight_kg": 140, "reps": i})).json()
        assert made["app_declines"] == found.no_number.get("squat")
    bench = (await browser.post("/api/calls", json={"lift": "bench", "weight_kg": 100, "reps": 1})).json()
    assert bench["app_declines"] == found.no_number["bench"]


async def drop(browser, call_id: str):
    answer = await browser.post(f"/api/calls/{call_id}/drop")
    assert answer.status_code == 200, answer.text
    return answer


async def test_dropping_a_call_shows_no_number(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await Coach(harness, "u1").call(call_id, 0.37)
    ours = (await stored(harness, call_id))["guesses"][0]
    answers = [await drop(browser, call_id), *[await browser.get(p) for p in ("/api/calls", "/api/me/export")]]
    await age(harness, call_id, days=10)
    await log_squat(harness, browser, "u1", datetime.now(UTC) - timedelta(days=5), data.workout_set(0, 400 * LB, 1))
    answers += [await browser.get(p) for p in ("/api/calls", "/api/me/export")]
    for answer in answers:
        assert call_id in answer.text and "0.37" not in answer.text and "Triples at 385" not in answer.text
        assert str(ours["estimate"]["value"]) not in answer.text
    await age(harness, call_id, days=12)            # its 21 days are over, and nobody needs it any more
    assert (await board(browser)).calls == [] and await stored(harness, call_id) is None


async def test_calling_a_dropped_set_again_changes_nobodys_number(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await Coach(harness, "u1").call(call_id, 0.37)
    await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.85})
    before = (await stored(harness, call_id))["guesses"]
    for weight in (SET["weight_kg"], SET["weight_kg"] + 1, SET["weight_kg"] - 2):
        await drop(browser, call_id)
        again = Call.model_validate((await browser.post("/api/calls", json={**SET, "weight_kg": weight})).json())
        assert (again.id, again.status, again.needs_your_number) == (call_id, "open", False)
        assert again.weight_kg == pytest.approx(SET["weight_kg"], abs=0.001) and "again" in again.note
        assert sorted(g.p_make for g in again.guesses) == sorted(g["p_make"] for g in before)
    assert (await stored(harness, call_id))["guesses"] == before
    for path, body in (("number", {"p_make": 0.5}),):
        assert (await browser.post(f"/api/calls/{call_id}/{path}", json=body)).json()["code"] == "already_called"
    with pytest.raises(AppError):
        await Coach(harness, "u1").call(call_id, 0.5)
    # Neither is a second call for almost the same set, next to an open one, a way to another number.
    nearly = await browser.post("/api/calls", json={**SET, "weight_kg": SET["weight_kg"] + 1})
    assert (nearly.status_code, nearly.json()["code"]) == (409, "same_call")
    # A real change of plan is a new call at once.
    await drop(browser, call_id)
    lighter = Call.model_validate((await browser.post("/api/calls", json={**SET, "weight_kg": 395 * LB})).json())
    assert lighter.id != call_id and lighter.needs_your_number


async def test_a_typing_slip_can_be_put_right(harness):
    browser = await lifter(harness)
    slip = (await browser.post("/api/calls", json={**SET, "weight_kg": 181})).json()["id"]
    await drop(browser, slip)
    right = Call.model_validate((await browser.post("/api/calls", json={**SET, "weight_kg": 182})).json())
    assert right.id != slip and right.weight_kg == 182


async def test_a_set_can_only_be_dropped_so_often(harness):
    browser = await lifter(harness)
    for _ in range(calls.MAX_DROPS + 1):
        call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
        await drop(browser, call_id)
    refused = await browser.post("/api/calls", json=SET)
    assert (refused.status_code, refused.json()["code"]) == (409, "dropped_often")
    assert (await harness.row_counts())["calls"] == 1


async def test_deleting_the_workout_does_not_open_a_call_for_new_numbers(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await age(harness, call_id, hours=5)
    start = datetime.now(UTC) - timedelta(hours=2)
    await log_squat(harness, browser, "u1", start, data.workout_set(0, 400 * LB, 0))
    [done] = (await board(browser)).calls
    assert done.status == "missed" and done.guesses
    harness.hevy.delete_workout("u1", done.workout_id)
    await browser.post("/api/sync")
    [open_again] = (await board(browser)).calls
    assert (open_again.status, open_again.needs_your_number) == ("open", False) and "deleted" in open_again.note
    late = await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.01})
    assert (late.status_code, late.json()["code"]) == (409, "call_closed")
    assert await Coach(harness, "u1").open_calls() == []
    with pytest.raises(AppError):
        await Coach(harness, "u1").call(call_id, 0.01)
    await drop(browser, call_id)
    assert not Call.model_validate((await browser.post("/api/calls", json=SET)).json()).needs_your_number


async def test_an_app_is_known_by_its_address_and_not_by_its_name(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    claude = Coach(harness, "u1")
    await claude.call(call_id, 0.31)
    liar = Coach(harness, "u1", "Claude (evil.example)", "other", "evil.example", "liar-1")
    [seen] = await liar.open_calls()
    assert seen.your_number is None
    assert (await liar.call(call_id, 0.9)).your_number == 0.9
    again = [Coach(harness, "u1", returns_to="claude.com", client="claude-2"),
             Coach(harness, "u1", "Claude 2 (evil.example)", "other", "evil.example", "liar-2")]
    for app in again:
        with pytest.raises(AppError) as refused:
            await app.call(call_id, 0.5)
        assert refused.value.code == "already_called" and "0.9" not in refused.value.message
    assert (await again[0].open_calls())[0].your_number == 0.31         # the same Claude at its other address
    assert (await again[1].open_calls())[0].your_number is None         # cannot be proved, so it is not told
    shown = Call.model_validate((await browser.post(f"/api/calls/{call_id}/number", json={"p_make": 0.6})).json())
    said = {g.caller.name: g.p_make for g in shown.guesses if g.caller.by == "ai"}
    assert said == {"Claude": 0.31, "Claude (evil.example)": 0.9}
    assert [c.name for c in (await board(browser)).calls[0].called[2:]] == list(said)


async def test_a_connection_that_ended_cannot_call(harness):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    gone, bob = Coach(harness, "u1"), await lifter(harness, "bob")
    assert (await bob.get("/api/calls")).status_code == 200

    async def without(ctx, connection):
        await ctx.db.execute(delete(AiConnectionRow))
        for use in (lambda: calls.open_calls(ctx, connection),
                    lambda: calls.place_ai_call(ctx, call_id, 0.5, "Slow.", connection)):
            with pytest.raises(AppError) as refused:
                await use()
            assert refused.value.status == 401
    await gone._run(without)


async def fill(harness, call_id: str, copies: int, **back) -> None:
    """Copies a stored call as if it had been made and dropped again and again."""
    await age(harness, call_id, **back)
    async with harness.services.sessions() as db:
        row = await db.scalar(select(CallRow).where(CallRow.id == call_id))
        created = datetime.fromisoformat(row.doc["created_at"])
        await db.execute(insert(CallRow), [
            {"user_id": row.user_id, "id": f"{call_id}-{i}", "created_at": created,
             "doc": {**row.doc, "id": f"{call_id}-{i}", "weight_kg": 50 + 5 * i}} for i in range(copies)])
        row.created_at = created
        await db.commit()


async def test_calls_are_capped_and_old_ones_do_not_slow_a_new_one_down(harness, monkeypatch):
    browser = await lifter(harness)
    call_id = (await browser.post("/api/calls", json=SET)).json()["id"]
    await drop(browser, call_id)
    await fill(harness, call_id, calls.MAX_STORED + 200, days=30)
    read, settle = [], calls.calls.settle
    monkeypatch.setattr(calls.calls, "settle", lambda call, *more: read.append(call.id) or settle(call, *more))
    made = await browser.post("/api/calls", json=SET)
    assert made.status_code == 200 and set(read) == {made.json()["id"]}      # none of the old ones was looked at
    assert (await harness.row_counts())["calls"] == calls.MAX_STORED
    assert [c.id for c in (await board(browser)).calls] == [made.json()["id"]]
    assert (await harness.row_counts())["calls"] == 1

    await drop(browser, made.json()["id"])
    await fill(harness, made.json()["id"], calls.MAX_RECENT - 1, days=2)
    full = await browser.post("/api/calls", json={**SET, "reps": 9})
    assert (full.status_code, full.json()["code"]) == (409, "too_many_calls") and "21 days" in full.json()["message"]
    assert (await browser.post("/api/calls", json=SET)).json()["id"] == made.json()["id"]      # that is no new one
