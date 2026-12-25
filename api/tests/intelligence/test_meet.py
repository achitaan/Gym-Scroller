import math
from statistics import NormalDist

import pytest

from second_attempt.contracts import Basis, Lift, LiftProgress, Measure, MeetRequest, TrendVerdict
from second_attempt.intelligence.meet import ATTEMPT_SIGMA, dots, meet_day_strength, plan, second_attempt_options


def progress(lift, kg, sigma=4.0):
    current = Measure(value=kg, unit="kg", sigma=sigma, confidence=0.8, basis=Basis.estimated) if kg else (
        Measure.missing("kg", "none"))
    return LiftProgress(lift=lift, template_ids=[], points=[], fitted=[], current_e1rm=current,
                        slope_kg_per_week=Measure.missing("kg/week", "none"), verdict=TrendVerdict.not_enough_data,
                        verdict_reason="")


FULL = {lift: progress(lift, kg) for lift, kg in ((Lift.squat, 200), (Lift.bench, 130), (Lift.deadlift, 240))}


def test_strength_is_wider_and_lower_than_the_gym_estimate():
    s = meet_day_strength(FULL[Lift.squat])
    # Named assumptions: 2% platform discount; 2% day, 2% estimate (4 of 200) and 2% platform spread in quadrature.
    assert s.mean == pytest.approx(196)
    assert s.sd == pytest.approx(196 * math.sqrt(3 * 0.02**2), rel=1e-6)


def test_repeated_single_weight_matches_the_analytic_answer():
    """All three attempts at one weight: P(total) follows from the normal distribution."""
    w = 196.0
    req = MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [w] * 3}, simulations=100_000)
    result = plan(req, FULL)
    s = meet_day_strength(FULL[Lift.squat])
    normal = NormalDist()
    for a in result.attempts:
        assert a.p_make == pytest.approx(0.5, abs=1e-3)
    # P(three misses) integrates over the shared strength of the day.
    dz = 0.001
    bomb = sum(normal.pdf(z) * normal.cdf((w - s.mean - s.sd * z) / (s.mean * ATTEMPT_SIGMA)) ** 3 * dz
               for z in (i * dz for i in range(-6000, 6000)))
    assert result.p_bomb_out == pytest.approx(bomb, abs=0.006)
    assert result.expected_total_kg == pytest.approx(w * (1 - bomb), abs=1.5)


def test_attempts_follow_the_rules_and_the_strategy():
    seconds = []
    for strategy, floor in (("safe", 0.97), ("balanced", 0.93), ("aggressive", 0.88)):
        result = plan(MeetRequest(strategy=strategy), FULL)
        assert len(result.attempts) == 9
        for lift in Lift:
            trio = [a for a in result.attempts if a.lift is lift]
            assert [a.number for a in trio] == [1, 2, 3]
            assert trio[0].weight_kg <= trio[1].weight_kg <= trio[2].weight_kg
            assert trio[0].p_make >= trio[1].p_make >= trio[2].p_make
            assert trio[0].p_make >= floor
            assert all(a.weight_kg % 2.5 == 0 for a in trio)
        seconds.append(sum(a.weight_kg for a in result.attempts if a.number == 2))
        assert result.total_p10_kg <= result.total_p50_kg <= result.total_p90_kg
        assert sum(p for _, p in result.histogram) == pytest.approx(1)
    assert seconds == sorted(seconds)


def test_p_make_falls_as_weight_rises():
    requests = [MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [w]}, simulations=1000)
                for w in range(150, 240, 10)]
    chances = [plan(r, FULL).attempts[0].p_make for r in requests]
    assert chances == sorted(chances, reverse=True) and chances[0] > 0.99 and chances[-1] < 0.01


def test_overrides_are_used_as_typed_and_the_rest_is_planned():
    result = plan(MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [171, 183]}), FULL)
    assert [a.weight_kg for a in result.attempts[:2]] == [171, 183]
    assert result.attempts[2].weight_kg >= 183


@pytest.mark.parametrize("typed", [[180, 170], [1, 2, 3, 4], [0], [float("nan")]])
def test_illegal_overrides_are_refused(typed):
    with pytest.raises(ValueError):
        plan(MeetRequest.model_construct(lifts=[Lift.squat], overrides_kg={Lift.squat: typed}, increment_kg=2.5,
                                         simulations=1000, strategy="safe", missed_openers={}), FULL)


def test_missed_opener_replans_without_lowering_the_bar():
    def req(**kw):
        return MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [180]}, **kw)

    fresh = plan(req(), FULL)
    once = plan(req(missed_openers={Lift.squat: 1}), FULL)
    assert [a.number for a in once.attempts] == [2, 3]
    assert once.attempts[0].weight_kg == 180
    assert once.attempts[0].p_make < fresh.attempts[0].p_make  # the miss is evidence
    assert once.p_bomb_out > fresh.p_bomb_out
    out = plan(req(missed_openers={Lift.squat: 3}), FULL)
    assert out.attempts == [] and out.p_bomb_out == 1 and out.expected_total_kg == 0


def test_a_technical_miss_leaves_strength_alone_but_the_bar_does_not_go_down():
    def req(**kw):
        return plan(MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [180]}, **kw), FULL)

    fresh, missed = req(), {"missed_openers": {Lift.squat: 1}}
    technical = req(**missed, miss_reasons={Lift.squat: "technical"})
    heavy = req(**missed, miss_reasons={Lift.squat: "strength"})
    assumed = req(**missed)
    assert technical.attempts[0].weight_kg == heavy.attempts[0].weight_kg == 180
    assert technical.attempts[0].p_make == pytest.approx(fresh.attempts[0].p_make)
    assert technical.attempts[1].weight_kg > 180 and heavy.attempts[0].p_make < 0.6
    assert heavy.attempts == assumed.attempts and heavy.p_bomb_out == assumed.p_bomb_out > technical.p_bomb_out
    assert "strength is left as it was" in technical.assumptions[-1]
    assert technical.assumptions[-1].endswith("the default is to repeat it.")
    assert "You said" in heavy.assumptions[-1] and "We assume" in assumed.assumptions[-1]
    # A reason without a miss, or for another lift, changes nothing.
    assert req(miss_reasons={Lift.squat: "technical"}) == fresh
    assert req(**missed, miss_reasons={Lift.bench: "technical"}) == assumed


def test_what_follows_an_attempt_is_given_for_both_results():
    fresh = plan(MeetRequest(lifts=[Lift.squat]), FULL)
    opener, second, third = fresh.attempts
    after_first, after_second = fresh.forks
    assert (after_first.after, after_first.if_made.weight_kg, after_first.if_missed.weight_kg) == (
        1, second.weight_kg, opener.weight_kg)
    assert (after_second.if_made.weight_kg, after_second.if_missed.weight_kg) == (third.weight_kg, second.weight_kg)
    assert after_second.if_made.p_make > third.p_make           # a good second is evidence
    # The fork says the same as planning again once it has happened.
    again = plan(MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [opener.weight_kg]},
                             missed_openers={Lift.squat: 1}), FULL)
    assert again.attempts[0].p_make == pytest.approx(after_first.if_missed.p_make)
    fork = again.forks[0]
    assert fork.after == 2 and fork.if_missed.weight_kg == opener.weight_kg < fork.if_made.weight_kg
    assert fork.if_missed.p_make < again.attempts[0].p_make
    assert plan(MeetRequest(lifts=[Lift.squat], missed_openers={Lift.squat: 2}), FULL).forks == []


@pytest.mark.parametrize("opener", [20, 400])
def test_a_result_nobody_would_expect_still_gives_numbers(opener):
    for misses in (0, 1, 2):
        result = plan(MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [opener]},
                                  missed_openers={Lift.squat: misses}), FULL)
        numbers = [a.p_make for a in result.attempts] + [f.if_made.p_make + f.if_missed.p_make for f in result.forks]
        assert all(math.isfinite(p) for p in numbers) and len(result.attempts) == 3 - misses


def test_bombing_one_lift_zeroes_the_whole_total():
    result = plan(MeetRequest(overrides_kg={Lift.bench: [400]}), FULL)
    assert result.p_bomb_out == 1 and result.total_p90_kg == 0


def test_missing_lifts_are_reported_not_invented():
    some = {Lift.squat: FULL[Lift.squat], Lift.bench: progress(Lift.bench, None)}
    result = plan(MeetRequest(sex="male", bodyweight_kg=90), some)
    assert result.missing_lifts == [Lift.bench, Lift.deadlift]
    assert {a.lift for a in result.attempts} == {Lift.squat} and result.dots_p50 is None
    empty = plan(MeetRequest(), {})
    assert empty.attempts == [] and empty.expected_total_kg == 0 and len(empty.missing_lifts) == 3


def test_same_seed_same_plan():
    assert plan(MeetRequest(), FULL) == plan(MeetRequest(), FULL)


def test_second_attempt_options():
    deadlift = FULL[Lift.deadlift]
    made = second_attempt_options(deadlift, 215)
    assert {a.lift for a in made.values()} == {Lift.deadlift} and {a.number for a in made.values()} == {2}
    assert 215 < made["safe"].weight_kg <= made["balanced"].weight_kg <= made["aggressive"].weight_kg
    # The good opener is evidence of strength, so the same weight looks better than it did before the meet.
    before = plan(MeetRequest(lifts=[Lift.deadlift], overrides_kg={Lift.deadlift: [215, made["safe"].weight_kg]}), FULL)
    assert made["safe"].p_make > before.attempts[1].p_make
    missed = second_attempt_options(deadlift, 215, opener_made=False)
    assert {a.weight_kg for a in missed.values()} == {215}
    assert second_attempt_options(progress(Lift.squat, None), 100) == {}


def test_dots_against_published_value():
    # fitnessvolt.com/dots-calculator: 1,150 lb total at 185 lb bodyweight, male, scores 350.00.
    assert dots(1150 * 0.45359237, 185 * 0.45359237, "male") == pytest.approx(350.0, abs=0.05)


def test_dots_female_against_long_hand_polynomial():
    # 60 kg: -57.96288 + 817.050192 - 405.5959782 + 111.4250688 - 13.8749760 = 451.0414266
    assert dots(400, 60, "female") == pytest.approx(500 * 400 / 451.0414266, rel=1e-6)


def test_dots_needs_sex_and_bodyweight():
    assert plan(MeetRequest(), FULL).dots_p50 is None
    assert plan(MeetRequest(sex="female", bodyweight_kg=70), FULL).dots_p50 > 0


@pytest.mark.parametrize("increment", [2.5, 5 * 0.45359237])
def test_planned_attempts_after_a_typed_one_can_be_loaded(increment):
    request = MeetRequest(lifts=[Lift.squat], overrides_kg={Lift.squat: [171]}, increment_kg=increment)
    planned = [a.weight_kg for a in plan(request, FULL).attempts[1:]]
    planned += [a.weight_kg for a in second_attempt_options(FULL[Lift.squat], 171, increment_kg=increment).values()]
    assert all(w > 171 and w / increment == pytest.approx(round(w / increment), abs=1e-9) for w in planned)


def test_pound_plates_do_not_break_the_histogram():
    """One reachable total that floating point splits by a hair used to crash the plan."""
    for kg in range(30, 320, 7):
        for strategy in ("safe", "balanced", "aggressive"):
            result = plan(MeetRequest(lifts=[Lift.bench], strategy=strategy, increment_kg=5 * 0.45359237,
                                      simulations=1000), {Lift.bench: progress(Lift.bench, kg, kg * 0.02)})
            assert sum(p for _, p in result.histogram) == pytest.approx(1)


def test_a_needlessly_fine_increment_is_refused():
    with pytest.raises(ValueError, match="at least 0.25 kg"):
        plan(MeetRequest(increment_kg=1e-9), {})
