import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from motion_paths import SHAPES, Path, deadlift, squat, track_of

from second_attempt.contracts import Basis, Lift, PhaseSpan, RepOutcome
from second_attempt.ghost.contracts import Corrections, GhostRep, RepOverride
from second_attempt.ghost.motion import build_motion, segment

S, B, D = Lift.squat, Lift.bench, Lift.deadlift


def run(p, lift, *args, **kw):
    tr = track_of(p, **kw)
    return segment(tr, build_motion(tr), lift, *args)


def bench(reps=1, **kw):
    return squat(reps, **{"rom": 0.35, "ecc": 1.2, "con": 1.2, "pause": 0.8, **kw})


SETS = [("squat", S, squat(5, fatigue=0.1)), ("bench", B, bench(6)), ("deadlift", D, deadlift(5)),
        ("squat_tng", S, squat(5, pause=0)), ("deadlift_tng", D, deadlift(5, floor=0)),
        ("deadlift_dropped", D, deadlift(3, dropped=True))]
CAPTURE = [dict(), dict(noise=0.3, fps=60), dict(noise=3, fps=24), dict(noise=1, vfr=True, dropout=0.15),
           dict(noise=1, calibrated=False), dict(noise=1, calibrated=False, plate=False)]


@pytest.mark.parametrize("cap", CAPTURE, ids=str)
@pytest.mark.parametrize("name, lift, path", SETS, ids=[s[0] for s in SETS])
def test_sets(name, lift, path, cap):
    con = path.spans("con")
    reps = run(path, lift, **cap)
    assert [r.index for r in reps] == list(range(1, len(con) + 1))
    tol = 0.25 if cap.get("noise", 0.5) >= 3 else 0.18 if "dropout" in cap else 0.12
    for r, (a, b) in zip(reps, con, strict=True):
        assert r.outcome == RepOutcome.completed
        assert abs(r.concentric.start_s - a) < tol
        assert abs(r.concentric.end_s - b) < tol + 0.1
        if r.rom.value is not None and r.rom.unit == "m":
            assert r.rom.value == pytest.approx(0.35 if lift == B else 0.55, abs=0.03)
        assert (r.eccentric is None) == ("dropped" in name)
        assert r.order == ("concentric_first" if lift == D else "eccentric_first")
        if r.eccentric:
            assert (r.eccentric.start_s >= r.concentric.end_s if lift == D
                    else r.eccentric.end_s <= r.concentric.start_s)
        if "tng" in name or lift == D:
            assert r.pause is None and r.pause_duration.value is None and r.pause_duration.reason


@pytest.mark.parametrize("fps", [24, 30, 60])
def test_boundaries_and_sigma(fps):
    """Concentric start is close on average and its claimed sigma is honest."""
    p = squat()
    a, _ = p.spans("con")[0]
    err, z = [], []
    for seed in range(12):
        r = run(p, S, fps=fps, seed=seed)[0]
        err.append(r.concentric.start_s - a)
        z.append(err[-1] / r.boundary_sigma_s)
    assert abs(np.mean(err)) < 0.04 and np.std(err) < 0.04      # minimum jerk reads slightly late
    assert np.mean(np.abs(z) < 2) > 0.85


@pytest.mark.parametrize("shape", list(SHAPES))
def test_concentric_start_for_different_start_shapes(shape):
    """The boundary must not depend on one assumed velocity profile."""
    err, sig = [], []
    for lift, p in ((S, squat(3, pause=0.3, shape=shape)), (B, bench(3, shape=shape)),
                    (D, deadlift(3, shape=shape))):
        for seed in range(3):
            for r, (a, _) in zip(run(p, lift, seed=seed), p.spans("con"), strict=True):
                err.append(r.concentric.start_s - a)
                sig.append(r.boundary_sigma_s)
    err, sig = np.array(err), np.array(sig)
    assert abs(err.mean()) < 0.04 and np.abs(err).mean() < 0.045 and np.abs(err).max() < 0.12
    assert np.mean(np.abs(err) < 2 * sig) > 0.85


@pytest.mark.parametrize("pause", [0.3, 0.6, 1.2])
def test_pause_duration(pause):
    r = run(bench(pause=pause), B)[0]
    assert r.pause_duration.value == pytest.approx(pause, abs=0.12)


@pytest.mark.parametrize("lift, path", [
    (S, squat(dip=1.0)), (S, squat(dip=1.4)), (B, bench(3, dip=1.3)), (D, deadlift(dip=1.4)),
    (D, deadlift(3, dip=1.0))])
def test_hitch_does_not_split_a_rep(lift, path):
    reps = run(path, lift)
    assert len(reps) == len(path.spans("con"))
    for r in reps:
        assert r.outcome == RepOutcome.completed
        assert r.sticking and r.sticking.depth > 0.9


# ---------- things that are not reps ----------
def test_static_and_noise_only():
    assert run(Path().rest(6), S) == []
    assert run(Path().rest(6), D, noise=3) == []


@pytest.mark.parametrize("lift", [S, B, D])
def test_wobble_and_unrack_are_not_reps(lift):
    p = Path().rest(0.6).move(0.06, 0.4).rest(0.4).move(-0.04, 0.5).rest(0.5).move(0.03, 0.3).rest(1)
    assert run(p, lift) == []


def test_setup_before_deadlift_ignored():
    """Plates loaded and slack pulled: small lifts, then one real pull."""
    p = Path().rest(0.5).move(0.05, 0.4).rest(0.5).move(-0.05, 0.4).rest(1).move(0.02, 0.3).rest(0.6)
    p.move(0.53, 1.4, "con").rest(0.7).move(-0.55, 1.2).rest(0.6)
    reps = run(p, D)
    assert len(reps) == 1
    assert reps[0].concentric.start_s == pytest.approx(p.spans("con")[0][0], abs=0.12)


# ---------- outcome ----------
@pytest.mark.parametrize("cap", [dict(), dict(noise=3, fps=24), dict(noise=1, calibrated=False, plate=False)],
                         ids=str)
@pytest.mark.parametrize("lift, path", [
    (S, squat(fail=0.3)), (S, squat(fail=0.6)), (S, squat(3, fail=0.5)), (B, bench(fail=0.4)),
    (B, bench(4, fail=0.6)), (D, deadlift(3, fail=0.5))])
def test_failed_last_rep(lift, path, cap):
    reps = run(path, lift, **cap)
    n = len(path.spans("con"))
    assert [r.outcome for r in reps] == [RepOutcome.completed] * (n - 1) + [RepOutcome.failed]
    a, b = path.spans("con")[-1]
    assert abs(reps[-1].concentric.start_s - a) < 0.2 and abs(reps[-1].concentric.end_s - b) < 0.3


def test_spotter_help_after_failure_is_not_a_success():
    p = Path().rest(0.8).move(-0.55, 1.5, "ecc").rest(0.3).move(0.22, 1.0, "con").rest(0.1)
    p.move(-0.2, 0.6).rest(0.8).move(0.53, 2.0).rest(1)
    reps = run(p, S)
    assert len(reps) == 1 and reps[0].outcome == RepOutcome.failed


def test_descends_and_never_comes_up():
    p = Path().rest(1).move(-0.55, 1.5, "ecc").rest(2.5)
    reps = run(p, S)
    assert len(reps) == 1 and reps[0].outcome == RepOutcome.failed
    assert reps[0].needs_review and reps[0].sticking is None


def test_stall_until_the_clip_ends():
    p = Path().rest(1).move(-0.55, 1.5, "ecc").rest(0.3).move(0.25, 1.2, "con").rest(1.5)
    r = run(p, S)[0]
    assert r.outcome == RepOutcome.failed and r.outcome_confidence <= 0.7


def test_clip_cut_mid_drive_is_uncertain():
    p = Path().rest(1).move(-0.55, 1.5, "ecc").rest(0.3).move(0.55, 1.6, "con")
    tr = track_of(p)
    tr.frames = [f for f in tr.frames if f.t < p.spans("con")[0][0] + 0.75]
    r = segment(tr, build_motion(tr), S)[0]
    assert r.outcome == RepOutcome.uncertain and r.needs_review


def test_lone_deadlift_uses_absolute_cues():
    assert run(deadlift(), D)[0].outcome == RepOutcome.completed
    low = run(deadlift(fail=0.4), D)[0]
    assert low.outcome == RepOutcome.failed and low.outcome_confidence < 0.85
    # Without a scale nothing says how high 0.4 ROM is: admit it.
    blind = run(deadlift(fail=0.4), D, calibrated=False, plate=False)[0]
    assert blind.outcome == RepOutcome.uncertain and blind.needs_review


def test_declared_outcome_applies_to_last_rep():
    reps = run(squat(3), S, Corrections(), RepOutcome.failed)
    assert [r.outcome for r in reps] == [RepOutcome.completed] * 2 + [RepOutcome.failed]
    assert reps[-1].outcome_confidence == 1.0


# ---------- gaps, clipping, manual ----------
def test_hidden_bottom_asks_for_review():
    p = squat()
    a, _ = p.spans("con")[0]
    r = run(p, S, gaps=[(a - 0.5, a + 0.25)])[0]
    assert r.needs_review and r.rom.value is None and r.rom.reason
    assert not run(p, S)[0].needs_review


def test_manual_reps_replace_auto():
    p = squat(3)
    a, b = p.spans("con")[1]
    e0, e1 = p.spans("ecc")[1]
    fix = Corrections(reps=[RepOverride(start_s=e0, end_s=b, eccentric=PhaseSpan(start_s=e0, end_s=e1),
                                        concentric=PhaseSpan(start_s=a, end_s=b), outcome=RepOutcome.failed)])
    reps = run(p, S, fix)
    assert len(reps) == 1
    r = reps[0]
    assert (r.source, r.outcome, r.concentric.start_s, r.concentric.end_s) == ("manual", "failed", a, b)
    assert r.rom.value == pytest.approx(0.55, abs=0.01)
    assert run(p, S, Corrections(reps=[])) == []
    off = Corrections(reps=[RepOverride(start_s=90, end_s=92, concentric=PhaseSpan(start_s=90, end_s=92))])
    assert run(p, S, off)[0].rom.value is None


# ---------- measures ----------
def measures(r: GhostRep):
    return [r.rom, r.mean_velocity, r.peak_velocity, r.concentric_duration, r.eccentric_duration,
            r.pause_duration, r.drift]


@pytest.mark.parametrize("kw, unit", [(dict(), "m"), (dict(calibrated=False), "plate"),
                                      (dict(sigma_rel=0.08), "plate"),
                                      (dict(calibrated=False, plate=False), "px")])
def test_units_follow_the_scale(kw, unit):
    r = run(squat(dip=0.7), S, **kw)[0]
    basis = Basis.measured if unit == "m" else Basis.estimated
    v = "m/s" if unit == "m" else f"{unit}/s"
    assert [m.unit for m in measures(r)] == [unit, v, v, "s", "s", "s", unit]
    assert r.sticking.min_velocity.unit == v
    assert r.rom.basis == r.mean_velocity.basis == r.sticking.min_velocity.basis == basis
    for m in measures(r):
        assert (m.value is None and m.reason) or (m.sigma > 0 and math.isfinite(m.value))


def test_scale_error_is_combined():
    small, big = (run(squat(), S, sigma_rel=s)[0].rom for s in (0.0, 0.04))
    assert big.value == pytest.approx(small.value)
    assert big.sigma == pytest.approx(math.hypot(small.sigma, 0.04 * big.value))


def test_measures_are_calibrated():
    p = squat(dip=0.6)
    a, b = p.spans("con")[0]
    peak = p.build()[2].max()
    z = {"rom": [], "mean": [], "peak": [], "dur": []}
    for seed in range(16):
        r = run(p, S, noise=1, seed=seed, sigma_rel=0.0)[0]
        z["rom"].append((r.rom.value - 0.55) / r.rom.sigma)
        z["mean"].append((r.mean_velocity.value - 0.55 / (b - a)) / r.mean_velocity.sigma)
        z["peak"].append((r.peak_velocity.value - peak) / r.peak_velocity.sigma)
        z["dur"].append((r.concentric_duration.value - (b - a)) / r.concentric_duration.sigma)
    for k, v in z.items():
        assert np.mean(np.abs(v) < 2) > 0.8, k


# ---------- sticking region ----------
def test_sticking_region_found_where_it_is():
    p = squat(dip=0.6)
    t1, _, v1, _ = p.build()
    a, b = p.spans("con")[0]
    q = (t1 > a + 0.35 * (b - a)) & (t1 < a + 0.6 * (b - a))
    t_true, v_true = t1[q][np.argmin(v1[q])], v1[q].min()
    for seed in range(6):
        s = run(p, S, seed=seed)[0].sticking
        assert s.start_s < s.min_s < s.end_s and s.start_height < s.min_height < s.end_height
        assert abs(s.min_s - t_true) < 0.06
        assert abs(s.min_velocity.value - v_true) < 0.05


@pytest.mark.parametrize("noise", [0.3, 1, 3])
def test_no_dip_no_sticking_region(noise):
    for seed in range(8):
        for lift, p in ((S, squat(3, dip=0)), (D, deadlift(3, dip=0))):
            assert all(r.sticking is None for r in run(p, lift, noise=noise, seed=seed))


def test_failed_rep_sticks_until_the_end():
    r = run(squat(fail=0.5), S)[0]
    assert r.sticking.end_s == pytest.approx(r.concentric.end_s, abs=0.02)
    assert r.sticking.depth > 0.85


def test_time_shift():
    a, b = run(squat(2), S)[1], run(squat(2), S, t0=37.25)[1]
    assert b.concentric.start_s - a.concentric.start_s == pytest.approx(37.25, abs=1e-3)
    assert b.rom.value == pytest.approx(a.rom.value, abs=1e-5)


@settings(max_examples=60, deadline=None)
@given(moves=st.lists(st.tuples(st.floats(-0.6, 0.6), st.floats(0.15, 2), st.floats(0, 1)),
                      min_size=1, max_size=8),
       lift=st.sampled_from([S, B, D]), noise=st.floats(0.3, 3), gap=st.floats(0, 6), seed=st.integers(0, 99))
def test_arbitrary_motion_gives_consistent_reps(moves, lift, noise, gap, seed):
    p = Path().rest(0.4)
    for dist, dur, rest in moves:
        p.move(dist, dur).rest(rest)
    tr = track_of(p, noise=noise, seed=seed, gaps=[(gap, gap + 0.5)], dropout=0.1)
    m = build_motion(tr)
    last = -math.inf
    for r in segment(tr, m, lift):
        assert m.t[0] - 1e-6 <= r.start_s <= r.concentric.start_s
        assert r.concentric.start_s < r.concentric.end_s <= r.end_s <= m.t[-1] + 1e-6
        assert r.concentric.start_s >= last - 1e-6
        last = r.concentric.end_s
        for span in filter(None, (r.eccentric, r.pause)):
            assert span.start_s < span.end_s
        for x in measures(r):
            assert (x.value is None and x.reason) or (math.isfinite(x.value) and math.isfinite(x.sigma))


@pytest.mark.parametrize("lift, path", [(S, squat(fail=0.5)), (B, bench(3, fail=0.4)),
                                        (D, deadlift(3, fail=0.5))])
@pytest.mark.parametrize("noise", [0.5, 2])
def test_failed_rep_ends_at_the_reversal(lift, path, noise):
    a, b = path.spans("con")[-1]
    wide = Corrections(reps=[RepOverride(start_s=a, end_s=b + 0.5, outcome=RepOutcome.failed,
                                         concentric=PhaseSpan(start_s=a, end_s=b + 0.5))])
    for seed in range(4):
        tr = track_of(path, noise=noise, seed=seed)
        m = build_motion(tr)
        t, y = np.array(m.t), np.array(m.y)
        near = (t > a) & (t < b + 0.6)
        peak = t[near][np.argmax(y[near])] + 1 / 30                  # peak height, to one frame
        auto = segment(tr, m, lift)[-1]
        assert auto.concentric.end_s <= peak
        # Also when a person marks an end that is too late: their span stays, the sticking region is cut.
        for r in (auto, segment(tr, m, lift, wide)[-1]):
            assert r.outcome == RepOutcome.failed and r.sticking.min_velocity.value >= 0
            assert r.sticking.min_s <= r.sticking.end_s <= peak
