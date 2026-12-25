import re
from datetime import UTC, datetime, timedelta

import pytest

from second_attempt.contracts import (
    CoachBrief,
    ExerciseTemplate,
    ExperimentResult,
    ExperimentStatus,
    ExperimentVerdict,
    FailurePattern,
    Lift,
    LoggedExercise,
    LoggedSet,
    Measure,
    SetType,
)
from second_attempt.demo import lifter, seed
from second_attempt.demo.catalogue import TEMPLATES as DEMO_TEMPLATES
from second_attempt.intelligence.coach import brief
from second_attempt.intelligence.experiments import design
from second_attempt.intelligence.progress import lift_progress

from .builders import OF_LIFT, PAUSE_SQUAT, START, TEMPLATES, simulate, single, twice_weekly, workout
from .video import analysis

PULLDOWN = ExerciseTemplate(id="LP", title="Lat Pulldown (Cable)", type="weight_reps", equipment="machine")


def coach(log, day, analyses=(), experiments=(), templates=TEMPLATES) -> CoachBrief:
    now = datetime(day.year, day.month, day.day, 20, tzinfo=UTC)
    progress = {lift: lift_progress(log, templates, lift, day) for lift in Lift}
    result = brief(log, templates, progress, list(analyses), list(experiments), now)
    check(result, {w.id for w in log}, {a.id for a in analyses}, {e.id for e in experiments})
    return result


def check(b: CoachBrief, workouts: set[str], analyses: set[str], experiments: set[str]) -> None:
    """Holds for every brief, whatever the history."""
    assert 1 <= len(b.recommendations) <= 3
    assert [r.priority for r in b.recommendations] == list(range(1, len(b.recommendations) + 1))
    assert b.headline.endswith(".") and len(b.headline) <= 90 and b.workouts_considered == len(workouts) and b.steps
    known = {"workout": workouts, "analysis": analyses, "experiment": experiments}
    for r in b.recommendations:
        assert len(r.title) <= 60 and not r.title.endswith(".") and r.limits
        assert r.action != "open_proposal"
        for e in r.evidence:
            kind, _, ref = (e.ref or "rep:").partition(":")
            assert kind == "rep" or ref in known[kind]
        text = " ".join([b.headline, r.title, r.body, *r.limits, *(e.text for e in r.evidence)])
        assert not re.search(r"\b1 (sessions|sets|workouts|days)\b|\b0\d (January|February|March)", text)
        assert not re.search(r"\d kg|\blb\b|—|injured|\bpain\b", text)  # weights travel as Measures the UI can convert
    lifts = [r.lift for r in b.recommendations if r.kind in ("experiment", "film", "deload")]
    assert len(lifts) == len(set(lifts))


def last_day(log):
    return max(w.start_time.date() for w in log)


def stalled(seed=1):
    """Flat for ten weeks: the generator adds noise only."""
    return simulate(lambda d: 180, twice_weekly(10), noise=0.01, seed=seed)


def paused_test(log, **update):
    day = last_day(log)
    progress = lift_progress(log, TEMPLATES, Lift.squat, day)
    now = datetime(day.year, day.month, day.day, 19, tzinfo=UTC)
    exp = design(analysis(FailurePattern.grind_sticking, day=day), progress, TEMPLATES, now, "e1")
    return exp.model_copy(update={"started_on": day, "status": ExperimentStatus.running, **update})


def after_change(log, sessions):
    """Training continues with the added exercise; the first session only marks the start."""
    paused = LoggedExercise(
        index=1, template_id="PSQ", title=PAUSE_SQUAT.title, sets=[LoggedSet(index=0, weight_kg=130, reps=3)]
    )
    return log + [
        workout(last_day(log) + timedelta(days=4 * (i + 1)), [single(181)], extra=[paused]) for i in range(sessions + 1)
    ]


def test_empty_account():
    b = coach([], START, templates=[])
    assert (b.workouts_considered, b.data_window_days) == (0, 0)
    [only] = b.recommendations
    assert only.kind == "film" and only.action == "open_film" and only.evidence == []
    assert "found none" in b.steps[0]


def test_video_but_no_log():
    b = coach([], START, [analysis(FailurePattern.grind_sticking)], templates=[])
    assert b.recommendations[0].experiment.metric == "sticking_velocity"


def test_too_little_to_say_is_said():
    log = [workout(START, [LoggedSet(index=0, weight_kg=40, reps=12)], PULLDOWN)]
    b = coach(log, START, templates=[PULLDOWN])
    assert [r.kind for r in b.recommendations] == ["log_better"]
    assert b.recommendations[0].evidence[0].text == "1 workout logged so far."


def test_bodybuilder_gets_advice_on_what_they_do():
    log = [
        workout(START + timedelta(days=d), [LoggedSet(index=0, weight_kg=60 + d / 7, reps=8, rpe=9)], PULLDOWN)
        for d in twice_weekly(12)
    ]
    b = coach(log, last_day(log), templates=[PULLDOWN])
    top = b.recommendations[0]
    assert top.title == "Keep going on Lat Pulldown (Cable)" and top.lift is None
    assert not {"film", "meet", "experiment"} & {r.kind for r in b.recommendations}


def test_stall_without_video_proposes_one_test():
    log = stalled()
    top = coach(log, last_day(log)).recommendations[0]
    assert top.kind == "experiment" and top.action == "open_experiment" and top.lift is Lift.squat
    assert top.experiment.status is ExperimentStatus.proposed and top.experiment.metric == "e1rm"


def test_clear_video_finding_comes_first():
    log = stalled()
    day = last_day(log)
    log.append(
        workout(
            day - timedelta(days=1),
            [single(181), LoggedSet(index=1, weight_kg=190, reps=0), LoggedSet(index=2, weight_kg=190, reps=0)],
            id="misses",
        )
    )
    b = coach(log, day, [analysis(FailurePattern.grind_sticking, day=day, likelihood=0.44)])
    top = b.recommendations[0]
    assert top.kind == "experiment" and top.evidence[0].ref == "analysis:a1"
    assert top.experiment.source_analysis_id == "a1" and top.experiment.changes[0].template_id == "PSQ"
    assert all(r.lift is not Lift.squat for r in b.recommendations[1:] if r.kind == "film")


def test_today_is_no_surer_than_the_page_of_the_set():
    log = simulate(lambda d: 180 if d > 25 else 172 + 0.32 * d, twice_weekly(12))
    filmed, said = analysis(FailurePattern.grind_sticking, day=last_day(log)), {}
    for settled in (True, False):
        a = filmed.model_copy(update={"failure": filmed.failure.model_copy(update={"settled": settled})})
        first = coach(log, last_day(log), [a]).recommendations[0]
        assert first.action == "open_experiment"
        said[settled] = first.body
    assert "without being settled: " not in said[True]
    assert said[False].startswith("This fits best, without being settled: ")


@pytest.mark.parametrize(("kwargs", "signal"), [({"blocking": True}, "refilm"), ({"likelihood": 0.2}, "unclear")])
def test_unusable_video_asks_for_another_and_tests_nothing_from_it(kwargs, signal):
    log = simulate(lambda d: 180 + d / 7, [0, 5, 9])
    b = coach(log, last_day(log), [analysis(FailurePattern.grind_sticking, day=last_day(log), **kwargs)])
    [film] = [r for r in b.recommendations if r.lift is Lift.squat and r.action == "open_film"]
    assert film.id == f"{signal}-squat" and film.evidence[0].ref == "analysis:a1"
    assert all(r.experiment is None for r in b.recommendations)


@pytest.mark.parametrize(
    ("done", "headline"), [(0, "Your squat test has 6 sessions to go."), (5, "Your squat test has 1 session to go.")]
)
def test_running_test_counts_down_and_blocks_a_second(done, headline):
    before = stalled()
    exp = paused_test(before)
    log = after_change(before, done)
    b = coach(log, last_day(log), [analysis(FailurePattern.bar_drift, id="a2", day=last_day(log))], [exp])
    assert b.headline == headline
    assert b.recommendations[0].title == "Stick with paused squats"
    assert all(r.experiment is None for r in b.recommendations)


def test_finished_test_asks_to_be_read():
    before = stalled()
    log = after_change(before, 6)
    top = coach(log, last_day(log), [], [paused_test(before)]).recommendations[0]
    assert top.title == "Read your squat test result" and top.action == "open_experiment"


def test_baseline_phase_of_a_video_test():
    first = analysis(FailurePattern.grind_sticking, id="a0", day=START)
    exp = design(first, None, [], datetime(2026, 1, 5, 20, tzinfo=UTC), "e1")
    exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": START})
    b = coach([], START, [first], [exp], templates=[])
    assert b.headline == "Your squat test needs 4 more sessions before you change anything."


def test_proposed_test_is_started_not_duplicated():
    log = stalled()
    b = coach(log, last_day(log), [], [paused_test(log, status=ExperimentStatus.proposed, started_on=None)])
    assert b.recommendations[0].title == "Start testing paused squats"
    assert all(r.experiment is None for r in b.recommendations)


def test_what_an_ai_app_suggested_is_not_given_as_our_own_advice():
    log = stalled()
    day = last_day(log)
    waiting = paused_test(log, status=ExperimentStatus.proposed, started_on=None, suggested_by="Claude")
    assert coach(log, day, [], [waiting]) == coach(log, day, [], [])
    started = coach(log, day, [], [waiting.model_copy(update={"status": ExperimentStatus.running, "started_on": day})])
    assert started != coach(log, day, [], [])       # once the lifter starts it, it is a test like any other


@pytest.mark.parametrize(
    ("verdict", "title"),
    [
        (ExperimentVerdict.supported, "Keep your paused squats"),
        (ExperimentVerdict.not_supported, "Drop the paused squats"),
        (ExperimentVerdict.inconclusive, "Treat the paused squats as optional"),
    ],
)
def test_concluded_test_says_what_to_do_with_the_change(verdict, title):
    log = simulate(lambda d: 180 + d / 7, twice_weekly(10))
    result = ExperimentResult(
        verdict=verdict,
        effect=Measure(value=3, unit="kg", confidence=0.5),
        probability_better=0.9,
        n_baseline=16,
        n_intervention=6,
        explanation="",
        method="",
    )
    exp = paused_test(log, status=ExperimentStatus.concluded, result=result)
    found = {r.title: r for r in coach(log, last_day(log), [], [exp]).recommendations}
    assert found[title].evidence[0].value.value == 3 and found[title].action == "open_experiment"


def test_turned_down_or_disproved_change_is_not_proposed_again():
    log = stalled()
    day = last_day(log)
    video = analysis(FailurePattern.grind_sticking, id="new", day=day)
    assert coach(log, day, [video]).recommendations[0].experiment
    declined = paused_test(log, status=ExperimentStatus.abandoned)
    labels = [
        r.experiment.intervention.label for r in coach(log, day, [video], [declined]).recommendations if r.experiment
    ]
    assert "Paused squats" not in labels


@pytest.mark.parametrize(("off", "share"), [(18, 90), (40, 80), (120, 70)])
def test_layoff_comes_before_everything_and_blocks_tests(off, share):
    log = stalled()
    day = last_day(log) + timedelta(days=off)
    b = coach(log, day, [analysis(FailurePattern.grind_sticking, day=day)])
    assert b.headline == f"You are coming back from {off} days off."
    assert f"about {share}%" in b.recommendations[0].body and b.recommendations[0].action == "none"
    assert all(r.experiment is None for r in b.recommendations)


def test_first_week_back_still_counts_as_a_layoff():
    log = stalled()
    back = workout(last_day(log) + timedelta(days=20), [single(170)])
    b = coach([*log, back], back.start_time.date() + timedelta(days=2))
    assert b.headline == "You are coming back from 20 days off."


def test_sudden_jump_in_volume():
    def day_with(d, sets):
        return workout(
            START + timedelta(days=d), [LoggedSet(index=i, weight_kg=60, reps=12) for i in range(sets)], PULLDOWN
        )

    steady = [day_with(d, 10) for d in range(0, 35, 7)]
    calm = coach(steady, START + timedelta(days=30), templates=[PULLDOWN])
    assert "steady" not in calm.recommendations[0].title
    b = coach([*steady, day_with(30, 10), day_with(32, 10)], START + timedelta(days=34), templates=[PULLDOWN])
    # 30 sets in the last week against 10 in each earlier week.
    assert b.recommendations[0].title == "Hold your volume steady this week"
    assert "30 working sets" in b.recommendations[0].body and "about 10" in b.recommendations[0].body


def test_decline_asks_for_a_lighter_week():
    log = simulate(lambda d: 200 - 1.5 * d / 7, twice_weekly(12), noise=0.01)
    assert coach(log, last_day(log)).recommendations[0].kind == "deload"


def test_repeated_misses_ask_for_a_video():
    log = simulate(lambda d: 180 + d / 7, twice_weekly(10), noise=0.01)
    day = last_day(log)
    failed = [
        single(188),
        LoggedSet(index=1, weight_kg=195, reps=0),
        LoggedSet(index=2, type=SetType.failure, weight_kg=170, reps=4),
    ]
    b = coach([*log, workout(day + timedelta(days=2), failed, id="m")], day + timedelta(days=3))
    assert b.recommendations[0].title == "Film your next heavy squat"
    assert [e.ref for e in b.recommendations[0].evidence] == ["workout:m"]


def test_three_current_lifts_open_the_meet_planner():
    log = [
        w
        for lift, t in OF_LIFT.items()
        for w in simulate(lambda d: 150 + d / 7, twice_weekly(8), template=t, seed=len(lift))
    ]
    b = coach(log, last_day(log))
    assert "open_meet" in {r.action for r in b.recommendations}


def test_missing_rpe_is_noticed():
    log = [
        workout(START + timedelta(days=d), [LoggedSet(index=0, weight_kg=150 + d / 7, reps=5)])
        for d in twice_weekly(10)
    ]
    b = coach(log, last_day(log))
    [r] = [r for r in b.recommendations if r.kind == "log_better"]
    assert r.evidence[0].text.startswith("0 of your last ")


def test_demo_lifter_reads_as_one_story():
    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    log = lifter.workouts(now)
    filmed, tested = seed._filmed_set(log, now), seed._finished_experiment(log, now)
    miss = next(w for w in log if w.id == filmed.linked_workout_id)
    assert filmed.created_at.date() == miss.start_time.date() < now.date()      # filmed on the day it was missed
    assert miss.start_time < filmed.created_at <= now
    assert not any(w.start_time > miss.start_time and e.ref == f"workout:{w.id}" for w in log
                   for h in filmed.failure.hypotheses for e in [*h.evidence, *h.counter_evidence])
    b = coach(log, now.date(), [filmed], [tested], DEMO_TEMPLATES)
    first, second, _ = b.recommendations
    assert any(filmed.failure.open_because in limit for limit in first.limits)
    assert first.kind == "experiment" and first.lift is Lift.squat and first.evidence[0].ref == "analysis:demo-analysis"
    assert first.experiment.changes[0].template_id == "demo-pause-squat"
    assert second.lift is Lift.bench and second.title.startswith("Keep your back-off")
    assert b == coach(log, now.date(), [filmed], [tested], DEMO_TEMPLATES)


def test_no_extra_work_while_volume_has_jumped():
    log = stalled()
    day = last_day(log)
    log += [workout(day + timedelta(days=d), [LoggedSet(index=i, weight_kg=60, reps=12) for i in range(12)], PULLDOWN,
                    id=f"extra{d}") for d in (1, 2)]
    b = coach(log, day + timedelta(days=2), [analysis(FailurePattern.grind_sticking, day=day)],
              templates=[*TEMPLATES, PULLDOWN])
    assert "Hold your volume steady this week" in {r.title for r in b.recommendations}
    assert all(r.experiment is None for r in b.recommendations)


def test_coming_back_from_a_break_pauses_a_running_test_and_heavy_films():
    before = stalled()
    log = after_change(before, 2)
    b = coach(log, last_day(log) + timedelta(days=30), [], [paused_test(before)])
    assert "spoils the test you were running" in b.recommendations[0].body
    assert not {"film", "experiment", "deload"} & {r.kind for r in b.recommendations}


def test_training_every_two_weeks_is_not_a_layoff():
    log = simulate(lambda d: 180, list(range(0, 150, 14)), noise=0.01)
    b = coach(log, last_day(log) + timedelta(days=15))
    assert "coming back" not in b.headline


def test_no_trend_advice_for_a_lift_you_stopped():
    log = stalled() + simulate(lambda d: 100 + d / 7, twice_weekly(14), template=OF_LIFT[Lift.bench], noise=0.01)
    assert all(r.lift is not Lift.squat for r in coach(log, last_day(log)).recommendations)


def test_video_baseline_needs_two_weeks_not_only_five_videos():
    videos = [analysis(FailurePattern.grind_sticking, id=f"a{i}", day=START + timedelta(days=2 * i)) for i in range(5)]
    exp = design(videos[0], None, [], datetime(2026, 1, 5, 20, tzinfo=UTC), "e1")
    exp = exp.model_copy(update={"status": ExperimentStatus.running, "started_on": START})
    b = coach([], START + timedelta(days=8), videos, [exp], templates=[])
    assert b.headline == "Your squat test needs 1 more session before you change anything."
    assert "film 1 more session at the same load" in b.recommendations[0].body


def test_three_workouts_are_not_enough_for_a_meet_plan():
    log = [workout(START + timedelta(days=i), [single(150)], t) for i, t in enumerate(OF_LIFT.values())]
    assert "open_meet" not in {r.action for r in coach(log, last_day(log)).recommendations}


def test_pull_ups_and_runs_are_seen_but_cannot_be_followed():
    pull_up = ExerciseTemplate(id="PU", title="Pull Up", type="bodyweight_reps", equipment="none")
    run = ExerciseTemplate(id="RUN", title="Running", type="distance_duration", equipment="none")
    log = [
        workout(START + timedelta(days=3 * i), [LoggedSet(index=0, reps=8)], pull_up)
        if i % 2
        else workout(START + timedelta(days=3 * i), [LoggedSet(index=0, distance_m=5000, duration_s=1600)], run)
        for i in range(12)
    ]
    b = coach(log, last_day(log), templates=[pull_up, run])
    assert b.headline == "Your log has no exercise with enough weighted sets to follow yet."
    assert b.recommendations[0].evidence[0].text == "12 workouts logged so far."
