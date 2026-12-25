"""Settling, scoring and replaying calls. The rules are listed at the top of intelligence/calls.py."""
import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from second_attempt.contracts import Caller, CallGuess, Lift, LoggedSet, SetType, Workout
from second_attempt.intelligence import calls
from second_attempt.intelligence.calls import APP, YOU, CallRecord
from second_attempt.intelligence.meet import meet_day_strength
from second_attempt.intelligence.progress import lift_progress
from second_attempt.intelligence.strength import formula

from .builders import BENCH, START, TEMPLATES, simulate, twice_weekly, workout

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
CLAUDE = Caller(by="ai", name="Claude")
LB = 0.45359237


def logged(weight: float, reps: int | None, kind: str = "normal", rpe: float | None = None) -> LoggedSet:
    return LoggedSet(index=0, weight_kg=weight, reps=reps, type=SetType(kind), rpe=rpe)


def after(hours: float, *sets: LoggedSet, template=TEMPLATES[0], minutes: int = 60) -> Workout:
    """A workout that begins this many hours after the call was made."""
    start = NOW + timedelta(hours=hours)
    return workout(start.date(), list(sets), template, id=f"w{hours}").model_copy(
        update={"start_time": start, "end_time": start + timedelta(minutes=minutes)})


def record(weight: float = 180, reps: int = 3, **more) -> CallRecord:
    return CallRecord(id="c", created_at=NOW, lift=Lift.squat, weight_kg=weight, reps=reps, **more)


def settled(call: CallRecord, *log: Workout, days: float = 2, synced: float | None = None) -> calls.Verdict:
    now = NOW + timedelta(days=days)
    return calls.settle(call, calls.lift_sessions(log, TEMPLATES, call.lift), now,
                        now if synced is None else NOW + timedelta(days=synced))


@pytest.mark.parametrize(("sets", "status", "note"), [
    ([logged(180, 3)], "made", None),
    ([logged(180, 5)], "made", None),
    ([logged(180, 3, "failure")], "made", None),                    # to failure, with the reps in the bag
    ([logged(180, 2, "failure")], "missed", None),
    ([logged(180, 0)], "missed", None),
    ([logged(180, 2)], "missed", None),
    ([logged(180, 2, rpe=10)], "missed", None),
    ([logged(180, 1, "failure"), logged(180, 3)], "made", None),    # one good set is enough
    ([logged(180, 3), logged(180, 1, "failure")], "made", None),
    ([logged(185, 3)], "made", calls.HEAVIER),                      # proves it
    ([logged(185, 1, "failure")], "open", None),                    # proves nothing
    ([logged(185, 1, "failure"), logged(180, 2)], "missed", None),
    ([logged(175, 2, "failure")], "missed", calls.LIGHTER),         # proves it
    ([logged(175, 3), logged(175, 2, "failure")], "open", None),    # did it once, then got tired
    ([logged(190, 1), logged(150, 2, "failure")], "open", None),    # a failed back-off set after something heavier
    ([logged(175, 2)], "open", None),
    ([logged(180, 1, rpe=7)], "open", None),                        # stopped with the reps in hand: a change of plan
    ([logged(180, 1, rpe=7), logged(180, 2, "failure")], "missed", None),
    ([logged(180, 3, "warmup"), logged(180, 3, "dropset")], "open", None),
    ([logged(180, None)], "open", None),
    ([], "open", None),
])
def test_what_one_workout_says(sets, status, note):
    verdict = settled(record(), after(5, *sets))
    assert (verdict.status, verdict.note) == (status, note)


def test_pounds_are_matched_but_the_next_plate_is_not():
    call = record(round(405 * LB, 3), 1)
    assert settled(call, after(5, logged(183.7051, 1))).status == "made"
    assert settled(record(183.5, 1), after(5, logged(183.7051, 0))).status == "missed"
    assert settled(record(183.2, 1), after(5, logged(183.7051, 0))).status == "open"       # half a kilo is another load
    assert settled(record(100, 5), after(5, logged(99.8, 5))).note is None                 # 220 lb


def test_first_workout_with_an_answer_decides():
    light, other_lift = after(5, logged(140, 5)), after(6, logged(180, 3), template=BENCH)
    missed, made = after(30, logged(180, 1)), after(80, logged(180, 3))
    verdict = settled(record(), made, other_lift, missed, light, days=5)
    assert verdict.status == "missed" and verdict.session.workout_id == missed.id and verdict.decided_by.reps == 1


def test_a_workout_from_before_or_during_the_call():
    earlier, running = after(-5, logged(180, 3)), after(-0.5, logged(180, 3))
    assert settled(record(), earlier).status == "open"
    during = settled(record(), running, after(48, logged(180, 3)), days=4)
    assert (during.status, during.note) == ("void", calls.TOO_LATE)
    assert settled(record(), after(-0.5, logged(140, 5)), after(48, logged(180, 3)), days=4).status == "made"


def test_three_weeks_then_void_but_only_once_the_log_is_known():
    late, just = after(24 * 21 + 1, logged(180, 3)), after(24 * 21 - 1, logged(180, 3))
    assert settled(record(), days=20).status == "open"
    assert settled(record(), late, days=30).note == calls.EXPIRED
    assert settled(record(), just, days=30).status == "made"
    waiting = settled(record(), days=30, synced=10)
    assert (waiting.status, waiting.note) == ("open", calls.SYNC_FIRST)
    assert not calls.takes_numbers(record(), waiting, NOW + timedelta(days=30))


def test_dropping_does_not_hide_a_workout_that_already_began():
    dropped = record(guesses=[guess(YOU, 0.8)], dropped_at=NOW + timedelta(hours=10))
    assert settled(dropped, after(5, logged(180, 0))).status == "missed"
    assert settled(dropped, after(20, logged(180, 0))).note == calls.DROPPED


def guess(caller: Caller, p: float, hours: float = 0) -> CallGuess:
    return CallGuess(caller=caller, p_make=p, given_at=NOW + timedelta(hours=hours))


def at(hours: float) -> datetime:
    return NOW + timedelta(hours=hours)


def test_a_call_dropped_without_your_number_never_shows_the_others():
    dropped = record(guesses=[guess(APP, 0.41), guess(CLAUDE, 0.62)], dropped_at=at(10))
    for log in ([], [after(5, logged(180, 3))], [after(20, logged(180, 3))]):
        for days in (1, 30):
            shown = seen(dropped, *log, days=days)
            assert (shown.status, shown.guesses, shown.closest, shown.note) == ("void", [], [], calls.DROPPED)
    assert [g.p_make for g in seen(record(guesses=[guess(APP, 0.41)]), days=30).guesses] == [0.41]     # ran out


def reopened(call: CallRecord, weight: float, *log: Workout, hours: float = 20, reps: int = 3, lift=Lift.squat):
    return calls.to_reopen([call], lift, weight, reps, calls.lift_sessions(log, TEMPLATES, lift), at(hours))


def test_the_same_set_opens_the_dropped_call_again():
    yours, blank = [record(160, guesses=g, dropped_at=at(10)) for g in ([guess(APP, 0.4), guess(YOU, 0.7)],
                                                                      [guess(APP, 0.4)])]
    for same in (160, 160 + 0.2, 161, 158, 162.2):
        assert reopened(yours, same) is yours, same
    for other in (162.5, 157.5, 160 + 5 * LB):              # the next plate step is a change of plan
        assert reopened(yours, other) is None, other
    assert reopened(yours, 160, reps=4) is None and reopened(yours, 160, lift=Lift.bench) is None
    # Without a number of yours a slip in typing can be put right. The set itself still opens again as it was.
    assert reopened(blank, 160) is blank and reopened(blank, 161) is None
    assert reopened(yours, 160, hours=24 * 21 + 1) is None and reopened(record(160), 160) is None
    pick = lambda weight: calls.to_reopen(      # noqa: E731
        [blank, yours, record(162.5, guesses=[guess(YOU, 0.3)], dropped_at=at(12))], Lift.squat, weight, 3, [], at(20))
    assert pick(160) is yours and pick(162).weight_kg == 162.5


def test_a_set_done_in_the_meantime_is_a_new_question():
    dropped = record(160, guesses=[guess(YOU, 0.7)], dropped_at=at(10))
    assert reopened(dropped, 160, after(12, logged(160, 3)), hours=20) is None
    assert reopened(dropped, 160, after(12, logged(140, 3)), hours=20) is dropped
    assert reopened(dropped, 160, after(5, logged(160, 1)), hours=20) is None       # settled before it was dropped


def test_a_call_opened_again_is_not_settled_by_what_happened_in_between():
    call = record(guesses=[guess(YOU, 0.7)], pauses=[(at(10), at(20))])
    assert settled(call).note == calls.REOPENED
    assert settled(call, after(5, logged(180, 1))).status == "missed"                 # synced late: it was open then
    assert settled(call, after(12, logged(180, 1)), after(30, logged(180, 3))).status == "made"
    assert settled(call, after(19.5, logged(180, 1))).note == calls.TOO_LATE          # running when it was called again


def test_a_call_that_a_workout_settled_takes_no_more_numbers():
    call, now = record(guesses=[guess(APP, 0.4)]).model_copy(update={"closed_at": at(8)}), at(12)
    gone = settled(call)
    assert (gone.status, gone.note) == ("open", calls.UNSETTLED) and not calls.takes_numbers(call, gone, now)
    assert not calls.view(call, gone, now).needs_your_number
    assert settled(call, after(30, logged(180, 3))).status == "made"        # the numbers from before still count


def app_named(name: str, id: str | None, address: str | None = "evil.example") -> Caller:
    return Caller(by="ai", name=name, id=id, address=address)


def names(*callers: Caller) -> list[str]:
    call = seen(record(guesses=[guess(YOU, 0.5), *(guess(c, 0.5, i / 10) for i, c in enumerate(callers))]))
    [told] = calls.tell_apart([call])
    assert [g.caller for g in told.guesses] == told.called
    return [c.name for c in told.called[1:]]


def test_apps_with_one_name_can_be_told_apart():
    real, liar = app_named("Claude", "claude", "claude.ai"), app_named("Claude (evil.example)", "client:1")
    assert names(real) == ["Claude"] and names(liar, real) == ["Claude (evil.example)", "Claude"]
    one, two = (app_named(f"{name} (this computer)", f"client:{name}", "localhost") for name in ("Code", "code"))
    assert names(one, real, two) == ["Code (this computer), 1", "Claude", "code (this computer), 2"]


def test_an_app_is_followed_through_a_new_name():
    old, new = app_named("Claude", "claude"), app_named("Claude AI", "claude")
    twin = app_named("Claude", "client:9")
    log = [seen(record(guesses=[guess(YOU, 0.8), guess(caller, 0.5)]).model_copy(update={"id": str(i)}),
                after(5, logged(180, 3))) for i, caller in enumerate((new, new, old, old, old))]
    [duel] = calls.duels(calls.tell_apart(log))
    assert (duel.b.name, duel.calls, duel.b_off) == ("Claude AI", 5, pytest.approx(50))
    other = seen(record(guesses=[guess(old, 0.9), guess(twin, 0.1)]), after(5, logged(180, 3)))
    assert len(calls.duels([other])) == 1 and calls.duels([other])[0].calls == 1


def seen(call: CallRecord, *log: Workout, days: float = 2):
    return calls.view(call, settled(call, *log, days=days), NOW + timedelta(days=days))


def test_numbers_show_only_after_your_own():
    others = [guess(APP, 0.41), guess(CLAUDE, 0.62)]
    before = seen(record(guesses=others))
    assert before.guesses == [] and before.called == [APP, CLAUDE] and before.needs_your_number
    assert "0.41" not in before.model_dump_json() and "0.62" not in before.model_dump_json()
    after_yours = seen(record(guesses=[*others, guess(YOU, 0.8)]))
    assert [g.p_make for g in after_yours.guesses] == [0.8, 0.41, 0.62] and not after_yours.needs_your_number
    done = seen(record(guesses=others), after(5, logged(180, 3)))      # nothing left to sway
    assert len(done.guesses) == 2 and not done.needs_your_number and done.closest == [CLAUDE]


def test_a_number_given_after_the_workout_began_does_not_count():
    call = record(guesses=[guess(APP, 0.6), guess(CLAUDE, 0.7), guess(YOU, 0.99, hours=5)])
    result = seen(call, after(5, logged(180, 3)))
    assert {g.caller.by: g.counts for g in result.guesses} == {"you": False, "app": True, "ai": True}
    assert result.closest == [CLAUDE]
    assert [(d.a.by, d.b.by) for d in calls.duels([result])] == [("app", "ai")]


def test_scores_match_hand_computed_values():
    assert calls.brier(0.8, True) == pytest.approx(0.04) and calls.brier(0.8, False) == pytest.approx(0.64)
    # (0.04 + 0.64) / 2 = 0.34, and its root is 0.583
    assert calls.points_off([0.04, 0.64]) == pytest.approx(58.3095, abs=1e-4)
    results = [seen(record(guesses=[guess(APP, a), guess(YOU, y)]).model_copy(update={"id": str(i)}),
                    after(5, logged(180, reps)))
               for i, (a, y, reps) in enumerate([(0.9, 0.7, 3), (0.8, 0.6, 3), (0.3, 0.7, 1), (0.6, 0.9, 3),
                                                 (0.2, 0.5, 0)])]
    [duel] = calls.duels(results)
    app = (0.01 + 0.04 + 0.09 + 0.16 + 0.04) / 5            # 0.068
    you = (0.09 + 0.16 + 0.49 + 0.01 + 0.25) / 5            # 0.2
    assert (duel.a.by, duel.b.by, duel.calls) == ("you", "app", 5)
    assert duel.a_off == pytest.approx(100 * math.sqrt(you)) and duel.b_off == pytest.approx(100 * math.sqrt(app))
    assert results[2].closest == [APP] and results[3].closest == [YOU]


@pytest.mark.parametrize("belief", [0.1, 0.35, 0.8])
def test_the_honest_number_scores_best(belief):
    expected = {p: belief * calls.brier(p, True) + (1 - belief) * calls.brier(p, False)
                for p in np.arange(1, 100) / 100}
    assert min(expected, key=expected.get) == pytest.approx(belief)


def _settled_calls(numbers: list[tuple[dict, bool]]):
    out = []
    for i, (given, made) in enumerate(numbers):
        call = record(guesses=[guess(c, p) for c, p in given.items()]).model_copy(update={"id": str(i)})
        out.append(seen(call, after(5, logged(180, 3 if made else 1))))
    return out


class _Key(Caller):
    __hash__ = lambda self: hash((self.by, self.name))      # noqa: E731


def test_nobody_is_ranked_early_or_on_different_calls():
    you, app, claude = _Key(by="you"), _Key(by="app"), _Key(by="ai", name="Claude")
    four = calls.duels(_settled_calls([({you: 0.9, app: 0.2}, True)] * 4))[0]
    assert four.a_off is None and four.b_off is None and four.closer is None and "4 of 5" in four.reading
    apart = _settled_calls([({you: 0.9}, True)] * 6 + [({app: 0.9}, False)] * 6)
    assert calls.duels(apart) == []
    # Claude called only the easy ones. The others are compared with it on those alone.
    mixed = calls.duels(_settled_calls([({you: 0.9, app: 0.9, claude: 0.9}, True)] * 5
                                       + [({you: 0.9, app: 0.9}, False)] * 5))
    by_pair = {(d.a.by, d.b.by): d for d in mixed}
    assert by_pair["you", "ai"].calls == 5 and by_pair["you", "ai"].a_off == pytest.approx(10)
    assert by_pair["you", "app"].calls == 10 and by_pair["you", "app"].a_off > 60
    assert by_pair["you", "ai"].closer is None and by_pair["you", "ai"].reading.startswith("Too close")


def test_a_leader_needs_more_than_luck():
    you, app = _Key(by="you"), _Key(by="app")
    five = calls.duels(_settled_calls([({you: 0.9, app: 0.7}, True)] * 5))[0]
    assert five.a_off < five.b_off and five.closer is None          # all five one way: 2 in 32 by luck alone
    six = calls.duels(_settled_calls([({you: 0.9, app: 0.7}, True)] * 6))[0]
    assert six.closer.by == "you" and six.reading.startswith("You are closer")
    split = calls.duels(_settled_calls([({you: 0.6, app: 0.4}, True), ({you: 0.6, app: 0.4}, False)] * 10))[0]
    assert split.closer is None and split.reading.startswith("Too close")


# ---------- the app's own number ----------
def _log(weeks: int = 12, **kwargs) -> list[Workout]:
    return simulate(lambda d: 150 + 0.1 * d, twice_weekly(weeks), **kwargs)


def _says(weight: float, reps: int, log: list[Workout], idle: int = 3):
    return calls.forecast(log, TEMPLATES, Lift.squat, weight, reps, log[-1].start_time.date() + timedelta(days=idle))


def test_the_app_uses_the_gym_strength_without_the_platform_discount():
    log = _log()
    progress = lift_progress(log, TEMPLATES, Lift.squat, log[-1].start_time.date())
    platform, gym = meet_day_strength(progress), calls.gym_strength(progress, 1)
    assert gym.mean == progress.current_e1rm.value and platform.mean == pytest.approx(0.98 * gym.mean)
    assert gym.sd / gym.mean < platform.sd / platform.mean
    assert calls.gym_strength(progress, 6).sd > gym.sd             # this lifter only ever logs singles


def test_the_chance_falls_with_weight_and_reps_and_is_never_certain():
    log = _log()
    by_weight = [_says(w, 3, log).p_make for w in range(100, 200, 5)]
    assert by_weight == sorted(by_weight, reverse=True) and (by_weight[0], by_weight[-1]) == (0.99, 0.01)
    assert _says(140, 1, log).p_make > _says(140, 3, log).p_make > _says(140, 6, log).p_make
    even = _says(150, 1, log)
    assert even.needs_kg == 150 and _says(150, 4, log).needs_kg == pytest.approx(formula(150, 4))
    assert _says(even.estimate.value, 1, log).p_make == pytest.approx(0.5, abs=0.01)


def test_the_app_stays_out_when_it_knows_too_little():
    log = _log()
    assert "above 10 reps" in _says(80, 11, log)
    assert "50 days ago" in _says(150, 3, log, idle=50)
    assert "needs 4 sessions" in _says(150, 3, log[:3]) and "has 3" in _says(150, 3, log[:3])
    assert "no working set" in calls.forecast([], TEMPLATES, Lift.squat, 100, 5, START)
    assert "no working set" in calls.forecast(log, TEMPLATES, Lift.bench, 100, 5, log[-1].start_time.date())
    assert _says(150, 3, log).caution is None
    unrated = [w.model_copy(update={"exercises": [e.model_copy(update={"sets": [
        s.model_copy(update={"rpe": None}) for s in e.sets]}) for e in w.exercises]}) for w in log]
    assert _says(150, 3, unrated).caution == calls.NO_RPE


def test_what_the_app_cannot_call_is_known_before_a_call_is_made():
    log = _log()
    for days, some in ((0, log), (40, log), (50, log), (400, log), (0, log[:3]), (0, [])):
        today = log[-1].start_time.date() + timedelta(days=days)
        said = {lift: calls.forecast(some, TEMPLATES, lift, 100, 3, today) for lift in Lift}
        assert calls.no_number(some, TEMPLATES, today) == {k: v for k, v in said.items() if isinstance(v, str)}
    assert calls.no_number(log, TEMPLATES, log[-1].start_time.date()).keys() == {Lift.bench, Lift.deadlift}


def test_the_chances_are_about_right_on_simulated_lifters():
    """Their true max is known. ``eval/intelligence/calls.py`` does this with lifters who are harder to read."""
    rng, pairs, truth = np.random.default_rng(5), [], 150 + 0.1 * (twice_weekly(8)[-1] + 3)
    for k in range(60):
        log = _log(8, seed=k, noise=0.02)
        for _ in range(12):
            weight = float(truth * (1 + rng.uniform(-0.09, 0.09)))
            pairs.append((_says(weight, 1, log).p_make, truth * (1 + rng.normal(0, 0.02)) >= weight))
    p, made = np.array(pairs, float).T
    for low, high in ((0, 0.2), (0.2, 0.8), (0.8, 1.01)):
        row = (p >= low) & (p < high)
        # Wide on purpose: the middle chances are about 10 points too careful, as eval/intelligence/calls.py shows.
        assert row.sum() > 100 and abs(p[row].mean() - made[row].mean()) < 0.12
    assert np.mean((p - made) ** 2) < 0.6 * made.mean() * (1 - made.mean())


# ---------- starting values and the replay ----------
def test_starting_values_are_sets_the_lifter_did():
    today = NOW.date()
    log = [after(-24 * d, logged(100 + d, 5), logged(120 + d, 3), logged(120 + d, 1, "failure"))
           for d in (3, 9, 16, 23)]
    log += [after(-24 * 6, logged(200, 0)), after(-24 * 80, logged(90, 5), template=BENCH)]
    found = calls.recent_top_sets(log, TEMPLATES, today)
    assert [(s.lift, s.weight_kg, s.reps) for s in found] == [(Lift.squat, kg, 3) for kg in (123, 129, 136)]
    assert calls.recent_top_sets([], TEMPLATES, today) == []


@pytest.mark.parametrize(("sets", "asked"), [
    ([logged(100, 5), logged(80, 8)], (100, 5, True)),
    ([logged(100, 2, "failure")], (100, 3, False)),
    ([logged(100, 0)], (100, 1, False)),
    ([logged(100, 5), logged(100, 4, "failure")], (100, 5, True)),
    ([logged(100, 5), logged(100, 6, "failure")], (100, 7, False)),
])
def test_the_question_a_past_session_answers(sets, asked):
    [session] = calls.lift_sessions([after(0, *sets)], TEMPLATES, Lift.squat)
    assert calls.asked_of(session) == asked


def _with_misses(weeks: int = 20, every: int = 6) -> list[Workout]:
    """Triples a little under the limit, and every few sessions one that is too heavy."""
    out = []
    for i, w in enumerate(_log(weeks, noise=0.0)):
        kg = w.exercises[0].sets[0].weight_kg
        top = logged(round(kg / 1.03), 1, "failure") if i % every == 5 else logged(round(kg / formula(1, 5)), 3, rpe=8)
        out.append(w.model_copy(update={"exercises": [w.exercises[0].model_copy(update={"sets": [top]})]}))
    return out


def test_the_replay_never_looks_ahead():
    log = _with_misses()
    before = calls.replay(log[:25], TEMPLATES)
    assert before.sets == before.made + len(before.misses) and before.misses
    everything = [s.model_dump() for s in _replayed(log[:25])]
    changed = [w.model_copy(update={"exercises": [e.model_copy(update={"sets": [logged(300, 1, rpe=10)]})
                                                  for e in w.exercises]}) for w in log[25:]]
    assert [s.model_dump() for s in _replayed(log[:25] + changed)][-len(everything):] == everything
    # Not even the set itself or a second workout of the same day may help.
    same_day = log[24].model_copy(update={"id": "again", "start_time": log[24].start_time + timedelta(hours=1)})
    assert _replayed([*log[:25], same_day])[0].p_make == _replayed(log[:25])[0].p_make


def _replayed(log):
    """Every replayed set, newest first."""
    kept = []
    original = calls._read_replay
    try:
        calls._read_replay = lambda found, capped: kept.extend(found)
        calls.replay(log, TEMPLATES)
    finally:
        calls._read_replay = original
    return kept


def test_the_replay_equals_the_number_the_app_would_have_given():
    log = _with_misses()
    newest = _replayed(log)[0]
    assert newest.day == log[-1].start_time.date()
    live = calls.forecast(log[:-1], TEMPLATES, Lift.squat, newest.weight_kg, newest.reps, newest.day)
    assert live.p_make == newest.p_make


def test_the_replay_reports_counts_and_its_limits():
    result = calls.replay(_with_misses(30), TEMPLATES)
    assert result.sets >= calls.ENOUGH_REPLAYED and sum(b.sets for b in result.bins) == result.sets
    assert sum(b.made for b in result.bins) == result.made < result.sets
    assert all(b.low <= b.said <= b.high for b in result.bins)
    assert f"Of {result.sets} heavy sets" in result.reading and str(result.made) in result.reading


def test_the_replay_does_not_flatter():
    never_missed = [w for w in _with_misses(30) if w.exercises[0].sets[0].type is SetType.normal]
    clean = calls.replay(never_missed, TEMPLATES)
    assert clean.bins == [] and clean.made == clean.sets and "cannot show" in clean.reading
    short = calls.replay(_with_misses(5), TEMPLATES)
    assert short.bins == [] and "too few" in short.reading
    assert "no heavy set" in calls.replay([], TEMPLATES).reading
    easy = [after(24 * d, logged(100, 3, rpe=6)) for d in range(0, 90, 3)]
    assert calls.replay(easy, TEMPLATES).sets == 0


def test_the_replay_of_a_long_log_is_capped():
    result = calls.replay(_with_misses(80), TEMPLATES)
    assert result.capped and result.sets <= calls.MAX_REPLAYED and "newest 120" in result.limits[-1]
