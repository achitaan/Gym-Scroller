import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from second_attempt import demo
from second_attempt.contracts import (
    CoachBrief,
    Experiment,
    LiftProgress,
    MeetPlan,
    Routine,
    RoutineProposal,
    SetAnalysis,
    Workout,
)
from second_attempt.demo import lifter
from second_attempt.demo.seed import CLIP
from second_attempt.storage import purge_expired
from second_attempt.storage.models import User

LISTS = ("workouts?limit=100", "templates", "routines", "analyses", "experiments", "progress")


async def test_demo_is_complete_and_never_touches_the_network(harness):
    browser = harness.browser()
    session = await browser.demo()
    assert session["is_demo"] and session["workout_count"] == lifter.WEEKS * 3
    get = browser.get
    workouts = [Workout.model_validate(w) for w in (await get("/api/workouts?limit=100")).json()]
    assert timedelta(0) < datetime.now(UTC) - workouts[0].start_time < timedelta(days=2)
    assert all(e.template_id.startswith("demo-") for w in workouts for e in w.exercises)

    progress = {p["lift"]: LiftProgress.model_validate(p) for p in (await get("/api/progress")).json()}
    assert set(progress) == {"squat", "bench", "deadlift"}
    # What the generator was told: squat strength is constant in the last ten weeks, deadlift rises 0.92 kg a week.
    assert progress["squat"].verdict == "flat" and progress["squat"].missed_sets == 2
    assert progress["deadlift"].verdict == "improving"
    assert abs(progress["squat"].current_e1rm.value - 171) < 5
    assert abs(progress["deadlift"].current_e1rm.value - 211) < 6

    brief = CoachBrief.model_validate((await get("/api/coach")).json())
    assert brief.recommendations and brief.workouts_considered > 0
    assert len((await get("/api/exercise-history/demo-squat")).json()) == lifter.WEEKS
    assert (await get("/api/similar?lift=squat&load_kg=162.5&reps=2")).json()[0]["set"]["type"] == "failure"
    plan = MeetPlan.model_validate((await browser.post("/api/meet/plan", json={"sex": "male"})).json())
    assert len(plan.attempts) == 9 and plan.missing_lifts == [] and plan.dots_p50
    assert {(f.lift, f.after) for f in plan.forks} == {(lift, n) for lift in progress for n in (1, 2)}
    missed = {"lifts": ["squat"], "overrides_kg": {"squat": [150]}, "missed_openers": {"squat": 1}}
    chance = {}
    for reason in ("strength", "technical"):
        answer = await browser.post("/api/meet/plan", json=missed | {"miss_reasons": {"squat": reason}})
        chance[reason] = answer.json()["attempts"][0]["p_make"]
    assert chance["technical"] > chance["strength"] + 0.2
    wrong = await browser.post("/api/meet/plan", json=missed | {"miss_reasons": {"squat": "bad luck"}})
    assert wrong.status_code == 422
    assert (await browser.post("/api/sync")).json()["workouts"] == lifter.WEEKS * 3

    [past] = [Experiment.model_validate(e) for e in (await get("/api/experiments")).json()]
    assert past.is_demo and past.status == "concluded" and past.result.n_intervention == past.sessions_per_arm

    routine = Routine.model_validate((await get("/api/routines")).json()[0])
    proposal = (await browser.post("/api/proposals", json={
        "routine_id": routine.id, "reason": "test", "changes": [
            {"kind": "add_exercise", "template_id": "demo-pause-squat", "rationale": "x",
             "sets": [{"weight_kg": 127.5, "reps": 3}]}]})).json()
    applied = RoutineProposal.model_validate((await browser.post(f"/api/proposals/{proposal['id']}/apply")).json())
    assert applied.status == "applied" and applied.is_demo
    assert (await get("/api/routines")).json()[0]["exercises"][-1]["title"] == "Pause Squat (Barbell)"

    analyses = [SetAnalysis.model_validate(a) for a in (await get("/api/analyses")).json()]
    assert len(analyses) == int(CLIP.is_file())
    assert all(a.is_demo and a.id.startswith("demo-analysis") for a in analyses)
    assert harness.hevy.requests == []


async def test_many_demo_lifters_at_once(harness):
    first, second = harness.browser(), harness.browser()
    await first.demo()
    alone = await harness.row_counts()
    await second.demo()
    assert await harness.row_counts() == {table: 2 * n for table, n in alone.items()}

    async def everything(browser):
        return {path: (await browser.get(f"/api/{path}")).json() for path in LISTS}
    before = await everything(second)
    assert before["workouts?limit=100"] and before["routines"] and before["experiments"] and before["templates"]
    assert {len(v) for v in (await everything(first)).values()} == {len(v) for v in before.values()}

    assert (await first.post("/api/auth/disconnect")).status_code == 204
    assert (await first.get("/api/workouts")).status_code == 401
    assert await everything(second) == before
    assert await harness.row_counts() == alone


async def test_demo_leaves_no_trace(harness):
    browser = harness.browser()
    await browser.demo()
    await browser.demo()                    # pressing the button twice keeps one lifter
    assert (await harness.row_counts())["users"] == 1
    assert (await browser.post("/api/auth/logout")).status_code == 204
    assert set((await harness.row_counts()).values()) == {0}

    await browser.demo()
    async with harness.services.sessions() as db:
        await db.execute(update(User).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
        await purge_expired(db, datetime.now(UTC))
        await db.commit()
    assert set((await harness.row_counts()).values()) == {0}


async def test_demo_quota(harness):
    harness.services.demo_quota.limit = 1
    await harness.browser().demo()
    assert (await harness.browser().post("/api/auth/demo")).status_code == 429


def test_generator_is_deterministic():
    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    assert lifter.workouts(now) == lifter.workouts(now)
    squats = [s for w in lifter.workouts(now) for e in w.exercises if e.template_id == "demo-squat" for s in e.sets]
    assert sum(s.type == "failure" for s in squats) == 2


async def test_demos_started_in_the_same_hour_share_the_computing_but_not_the_data(harness):
    now = datetime(2026, 12, 25, 12, 59, tzinfo=UTC)
    assert await demo.prepare(now) is await demo.prepare(now.replace(minute=1))
    first, second = harness.browser(), harness.browser()
    await asyncio.gather(first.demo(), second.demo())
    assert (await first.delete("/api/analyses/demo-analysis")).status_code == 204
    assert (await second.get("/api/analyses/demo-analysis")).status_code == 200
