"""Real motion, real segmentation, ghost.synth reps (labelled truth), all modes."""

from __future__ import annotations

import numpy as np
import pytest
from conftest import request

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import Comparison, RepRef
from second_attempt.ghost.motion import build_motion, segment
from second_attempt.ghost.sync import RepSlice, compare
from second_attempt.ghost.synth.trajectories import Onset, make_rep, make_track

MODES = ["real_time", "position", "phase"]


def filmed(rec, lift, reps, seed) -> tuple[list[RepSlice], object]:
    track, truth = make_track(reps, seed=seed)
    motion = build_motion(track)
    found = segment(track, motion, Lift(lift))
    assert len(found) == len(truth.reps)
    return [
        RepSlice(RepRef(recording_id=rec, rep=r.index), rec, Lift(lift), 100.0, track, motion, r)
        for r in found
    ], truth


@pytest.mark.parametrize("lift", ["squat", "bench", "deadlift"])
def test_all_modes_on_synth(lift):
    (ref,), _ = filmed("ref", lift, make_rep(lift), 1)
    (twin,), _ = filmed("twin", lift, make_rep(lift), 2)
    (slow,), truth = filmed("slow", lift, make_rep(lift, onset=Onset(time_s=0.5, magnitude=-0.2)), 3)
    (miss,), _ = filmed("miss", lift, make_rep(lift, fail=True), 4)
    for mode in MODES:
        assert compare(twin, [ref], request(twin, [ref], mode)).earliest is None
        c = compare(slow, [ref], request(slow, [ref], mode, "vs_pr"))
        assert c.earliest.subject_s == pytest.approx(truth.reps[0].onset_s, abs=0.2)
        assert len(c.joints) == 5
        f = compare(miss, [ref], request(miss, [ref], mode, "success_vs_fail"))
        assert any("did not reach lockout" in q for q in f.limits)
        assert f.earliest is not None and f.earliest.subject_s < miss.rep.concentric.end_s
        for q in (c, f):
            m = q.maps[0]
            assert (np.diff(m.s_t) > 0).all() and (np.diff(m.r_t) >= 0).all()
            assert Comparison.model_validate_json(q.model_dump_json()) == q


def test_reps_of_one_set():
    reps, _ = filmed("set", "squat", [make_rep("squat", con_s=1.2 + 0.15 * k) for k in range(4)], 5)
    c = compare(reps[-1], reps[:1], request(reps[-1], reps[:1], "position", "first_vs_last"))
    assert "rep 1" in c.headline and c.differences.duration.value == pytest.approx(0.45, abs=0.12)
    assert not any("scale of each recording" in q for q in c.limits)
    b = compare(reps[-1], reps[:3], request(reps[-1], reps[:3], "reference_band"))
    assert b.band.n == 3 and "your usual range" in b.headline or b.earliest is None
