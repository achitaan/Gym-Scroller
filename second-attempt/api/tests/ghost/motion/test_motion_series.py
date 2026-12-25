import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from motion_paths import deadlift, squat, track_of

from second_attempt.contracts import Calibration, Lift
from second_attempt.ghost.contracts import OBSERVED, TrackState
from second_attempt.ghost.motion import (
    build_motion,
    build_scale,
    calibration_sufficient,
    sample,
    track_from_shared,
    track_to_shared,
)


def truth(p, m, column):
    return np.interp(np.array(m.t), p.build()[0], p.build()[column])


# ---------- scale ----------
@pytest.mark.parametrize("cal, ok", [
    (dict(method="none"), False),
    (dict(method="none", metres_per_pixel=0.003, sigma_rel=0.01), False),
    (dict(method="plate_diameter", sigma_rel=0.01), False),
    (dict(method="plate_diameter", metres_per_pixel=0.003), False),
    (dict(method="plate_diameter", metres_per_pixel=0.0, sigma_rel=0.01), False),
    (dict(method="plate_diameter", metres_per_pixel=0.003, sigma_rel=0.051), False),
    (dict(method="plate_diameter", metres_per_pixel=0.003, sigma_rel=0.05), True),
    (dict(method="manual", metres_per_pixel=0.003, sigma_rel=0.01), True),
])
def test_calibration_gate(cal, ok):
    got, reason = calibration_sufficient(Calibration(**cal))
    assert got is ok and len(reason) > 20


def test_scale_fallback_order():
    p = squat()
    assert build_scale(track_of(p)).unit == "m"
    plate = build_scale(track_of(p, calibrated=False))
    assert plate.unit == "plate" and plate.per_px == pytest.approx(1 / (0.45 * 300))
    px = build_scale(track_of(p, calibrated=False, plate=False))
    assert (px.unit, px.per_px, px.sigma_rel) == ("px", 1.0, 0.0)
    noisy = track_of(p, calibrated=False)
    for f in noisy.frames[::2]:
        f.sx = f.sy = 100
    assert build_scale(noisy).unit == "px"


# ---------- accuracy ----------
@pytest.mark.parametrize("path", [squat(dip=0.45), squat(dip=0.7), deadlift(dip=0.45),
                                  deadlift(dip=0.45, dropped=True)])
def test_velocity_bias_at_30_fps(path):
    """Requirement: peak bias < 3 %, sticking-minimum bias < 0.03 m/s at 0.5 px, 300 px/m, 30 fps."""
    t1, _, v1, _ = path.build()
    a, b = path.spans("con")[0]
    q = (t1 >= a) & (t1 <= b)
    n = int(q.sum())
    mid = slice(int(0.3 * n), int(0.6 * n))
    peak, low = [], []
    for seed in range(8):
        v = sample(build_motion(track_of(path, seed=seed)), t1[q], "vy")
        peak.append(np.nanmax(v) / v1[q].max() - 1)
        low.append(np.nanmin(v[mid]) - v1[q][mid].min())
    assert abs(np.mean(peak)) < 0.03
    assert abs(np.mean(low)) < 0.03


@pytest.mark.parametrize("noise, fps, claimed", [(0.3, 30, None), (0.5, 24, None), (1, 60, None),
                                                 (2, 30, None), (3, 30, None), (1, 30, 0.4), (0.5, 30, 1.5)])
def test_sigma_is_calibrated(noise, fps, claimed):
    """About 68 % of errors inside 1 sigma, even when the tracker misjudges its own noise."""
    p = squat(2, dip=0.45)
    pos, vel = [], []
    for seed in range(4):
        m = build_motion(track_of(p, noise=noise, fps=fps, seed=seed, claimed=claimed))
        e = np.array(m.y) - truth(p, m, 1)
        pos.extend(np.abs(e - np.median(e)) < m.sigma_pos)
        vel.extend(np.abs(np.array(m.vy) - truth(p, m, 2)) < m.sigma_v)
    assert 0.55 < np.mean(pos) < 0.85
    assert 0.55 < np.mean(vel) < 0.90


def test_vfr_agrees_with_cfr():
    p = squat()
    grid = np.linspace(1, p.now - 1, 400)
    a = build_motion(track_of(p, seed=1))
    b = build_motion(track_of(p, seed=2, vfr=True))
    d = sample(a, grid, "vy") - sample(b, grid, "vy")
    s = np.hypot(sample(a, grid, "sigma_v"), sample(b, grid, "sigma_v"))
    assert np.mean(np.abs(d) < 2 * s) > 0.9
    # Using index / fps instead of the raw clock would fail this.
    assert np.std(np.array(b.vy) - truth(p, b, 2)) < 0.02


def test_single_glitch_does_not_make_a_velocity_spike():
    p = squat()
    tr = track_of(p)
    tr.frames[20].cy -= 60
    m = build_motion(tr)
    assert np.max(np.abs(np.array(m.vy) - truth(p, m, 2))) < 0.15


# ---------- gaps ----------
def test_gap_is_not_an_observation():
    p = squat()
    m = build_motion(track_of(p, gaps=[(4.0, 4.6)]))
    t, seen, sp, sv = map(np.array, (m.t, m.observed, m.sigma_pos, m.sigma_v))
    hidden = (t >= 4.0) & (t <= 4.6)
    assert not seen[hidden].any() and seen[~hidden].all()
    mid = np.argmin(np.abs(t - 4.3))
    assert sp[mid] > 10 * np.median(sp[seen]) and sv[mid] > 3 * np.median(sv[seen])
    # The wrong predicted positions (60 px off) were ignored.
    e = np.array(m.y) - truth(p, m, 1)
    assert np.abs(e[hidden] - np.median(e)).max() < 5 * sp[hidden].max()
    q = sample(m, np.array([3.9, 4.3, 4.8, -1.0, 1e3, np.nan]), "y")
    assert np.isfinite(q).tolist() == [True, False, True, False, False, False]


def test_short_gap_is_interpolated():
    m = build_motion(track_of(squat(), gaps=[(4.0, 4.1)]))
    assert np.isfinite(sample(m, np.array([4.05]), "vy")).all()


@pytest.mark.parametrize("keep", [0, 1, 2, 4])
def test_almost_nothing_seen(keep):
    tr = track_of(squat())
    for f in tr.frames[keep:]:
        f.state, f.x, f.y, f.cx, f.cy = TrackState.lost, None, None, None, None
    m = build_motion(tr)
    assert len(m.t) == keep
    assert all(np.isfinite(getattr(m, c)).all() for c in ("x", "y", "vy", "ay", "sigma_v", "sigma_a"))
    assert np.isnan(sample(m, np.array([99.0]), "y")).all()


def test_repeated_timestamps_are_skipped():
    tr = track_of(squat())
    tr.frames[50].t = tr.frames[49].t
    m = build_motion(tr)
    assert np.all(np.diff(m.t) > 0) and 50 not in m.i


# ---------- properties ----------
@settings(max_examples=12, deadline=None)
@given(seed=st.integers(0, 10**6), t0=st.floats(0, 500), fps=st.sampled_from([24, 30, 60]),
       noise=st.floats(0.3, 3), drop=st.floats(0, 0.3))
def test_time_shift_and_observed(seed, t0, fps, noise, drop):
    p = squat(unrack=False)
    kw = dict(seed=seed, fps=fps, noise=noise, dropout=drop, vfr=True)
    tr = track_of(p, t0=t0, **kw)
    a, b = build_motion(track_of(p, **kw)), build_motion(tr)
    assert np.all(np.diff(b.t) > 0)
    np.testing.assert_allclose(a.vy, b.vy, atol=1e-5)
    np.testing.assert_allclose(np.array(a.t) + t0, b.t, atol=1e-9)
    state = {f.i: f.state in OBSERVED for f in tr.frames}
    assert b.observed == [state[i] for i in b.i]


@settings(max_examples=10, deadline=None)
@given(k=st.floats(0.2, 5), seed=st.integers(0, 1000))
def test_scale_equivariance(k, seed):
    p = squat(unrack=False)
    a = track_of(p, seed=seed)
    b = a.model_copy(deep=True)
    for f in b.frames:
        f.cx, f.cy, f.sigma_px = f.cx * k, f.cy * k, f.sigma_px * k
    b.calibration.metres_per_pixel /= k
    ma, mb = build_motion(a), build_motion(b)
    for c in ("y", "vy", "ay", "sigma_v"):
        np.testing.assert_allclose(getattr(ma, c), getattr(mb, c), rtol=1e-4, atol=1e-6)


# ---------- adapters ----------
def test_shared_round_trip():
    tr = track_of(squat(), gaps=[(4.0, 4.6)])
    shared = track_to_shared(tr, Lift.squat)
    back = track_from_shared(shared)
    for f, g in zip(tr.frames, back.frames, strict=True):
        assert g.t == f.t
        if f.state in OBSERVED:
            assert (g.x, g.y) == (f.x, f.y) and g.state in OBSERVED
        else:
            assert g.x is None and g.state == TrackState.lost          # a prediction is not an observation
    assert back.coverage == pytest.approx(tr.coverage)
    assert track_to_shared(back, Lift.squat).frames == shared.frames
    assert build_motion(back).scale.unit == "m"
