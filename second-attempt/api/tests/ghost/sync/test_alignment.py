from __future__ import annotations

import re

import numpy as np
import pytest
from conftest import PX, rep_slice, request

from second_attempt.contracts import Lift
from second_attempt.ghost.motion import sample
from second_attempt.ghost.sync import GhostCompareError, compare
from second_attempt.ghost.sync.alignment import MAX_SLOPE, dtw_path
from second_attempt.ghost.sync.types import first_passage

MODES = ["real_time", "position", "phase"]


def arr(q):
    return np.array([np.nan if v is None else v for v in q], float)


def channel(c, name):
    return next(ch for ch in c.channels if ch.name == name)


def test_first_passage_ignores_reversals():
    t = np.arange(7.0)
    y = np.array([0, 1, 2, 1.5, 1.8, 3, 2.9])
    got = first_passage(t, y, np.array([0, 1.7, 2, 2.4, 3, 3.1]))
    assert got[:2] == pytest.approx([0, 1.7])
    assert got[2] == pytest.approx(2)
    assert 4 < got[3] < 5  # crossed on the way from 1.8 to 3, not during the dip
    assert got[4] == pytest.approx(5)
    assert np.isnan(got[5])


def test_dtw_is_pinned_monotone_slope_limited_and_banded():
    u = np.linspace(0, 1, 100)
    a, b = np.sin(3 * u)[:, None], np.sin(3 * u**1.4)[:, None]
    i, j = dtw_path(a, b, band=0.2, diagonal=0.0)
    assert (i[0], j[0], i[-1], j[-1]) == (0, 0, 99, 99)
    di, dj = np.diff(i), np.diff(j)
    assert di.min() == dj.min() == 1 and max(di.max(), dj.max()) <= MAX_SLOPE
    assert np.minimum(di, dj).max() == 1
    assert np.abs(i - j).max() <= 20
    assert np.interp(50, i, j) / 99 == pytest.approx((50 / 99) ** (1 / 1.4), abs=0.02)


@pytest.mark.parametrize("mode", MODES)
def test_time_maps_are_raw_time_and_monotone(mode):
    a, b = rep_slice(rec="a", seed=1, t0=5.0), rep_slice(rec="b", seed=2, con_s=1.9, ecc_s=2.2, t0=40.0)
    m = compare(a, [b], request(a, [b], mode)).maps[0]
    s, r, held = np.array(m.s_t), np.array(m.r_t), np.array(m.held)
    assert (np.diff(s) > 0).all() and (np.diff(r) >= 0).all()
    assert s[0] <= a.rep.start_s + 1e-6 and s[-1] >= a.rep.end_s - 1e-6
    assert r.min() >= b.rep.start_s - 1e-6 and r.max() <= b.rep.end_s + 1e-6
    assert np.interp(a.rep.concentric.start_s, s, r) == pytest.approx(b.rep.concentric.start_s, abs=1e-6)
    if mode == "real_time":
        live = ~held
        assert r[live] - b.rep.concentric.start_s == pytest.approx(s[live] - a.rep.concentric.start_s)
        assert held[-1] == (s[-1] - a.rep.concentric.start_s > b.rep.end_s - b.rep.concentric.start_s + 1e-6)
    else:
        mid = (s > a.rep.concentric.start_s) & (s < a.rep.concentric.end_s)
        assert not held[mid].any()
        # same height at the same moment
        ya = sample(a.motion, s[mid], "y") - sample(a.motion, [a.rep.concentric.start_s], "y")
        yb = sample(b.motion, r[mid], "y") - sample(b.motion, [b.rep.concentric.start_s], "y")
        assert np.abs(ya - yb).max() < (0.02 if mode == "position" else 0.04)


def test_eccentric_playback_matches_height():
    a, b = rep_slice(rec="a", seed=1), rep_slice(rec="b", seed=2, ecc_s=2.6)
    m = compare(a, [b], request(a, [b], "position")).maps[0]
    e = a.rep.eccentric
    s = np.linspace(e.start_s + 0.2, e.end_s - 0.2, 20)
    r = np.interp(s, m.s_t, m.r_t)
    assert np.abs(sample(a.motion, s, "y") - sample(b.motion, r, "y")).max() < 0.02


def test_warping_never_touches_velocity():
    """The reference is the same lift performed twice as slowly. Differentiating on the warped axis would
    make both velocity curves equal; looking them up on the raw clock keeps the factor of two."""
    a = rep_slice(rec="a", noise=0.1, con_s=1.2, ecc_s=1.2)
    b = rep_slice(rec="b", noise=0.1, con_s=2.4, ecc_s=2.4)
    for mode in ("phase", "position"):
        c = compare(a, [b], request(a, [b], mode))
        g = np.array(c.grid)
        up = (g > 2.15) & (g < 2.85) if mode == "phase" else (g > 0.15) & (g < 0.85)
        va, vb = arr(c.subject.v)[up], arr(c.references[0].v)[up]
        assert np.median(va / vb) == pytest.approx(2, abs=0.05)
        assert np.abs(va / vb - 2).max() < 0.35
        elapsed = arr(channel(c, "elapsed").delta)[up]
        assert (np.diff(elapsed) < 0).all()  # the slower reference falls further and further behind
        assert elapsed[-1] < -0.8
        assert channel(c, "velocity").onset is not None
        assert channel(c, "elapsed").onset is not None
        # every v is literally the motion series at the stated raw time
        for curve, src in ((c.subject, a), (c.references[0], b)):
            t = arr(curve.t)
            assert arr(curve.v) == pytest.approx(sample(src.motion, t, "vy"), abs=1e-5, nan_ok=True)
            assert arr(curve.a) == pytest.approx(sample(src.motion, t, "ay"), abs=1e-5, nan_ok=True)
        if mode == "phase":
            down = (g > 0.2) & (g < 0.8)
            assert np.median(arr(c.subject.v)[down] / arr(c.references[0].v)[down]) == pytest.approx(
                2, abs=0.1
            )


def test_failed_rep_stops_at_its_height():
    a, b = rep_slice(rec="a", stop_at=0.62), rep_slice(rec="b", seed=3)
    c = compare(a, [b], request(a, [b], "position", "success_vs_fail"))
    seen = np.array([y is not None for y in c.subject.y])
    top = np.array(c.grid)[seen].max()
    assert top == pytest.approx(0.62, abs=0.02)
    assert all(y is not None for y in c.references[0].y)
    assert any("did not reach lockout" in q and re.search("6[123] %", q) for q in c.limits)
    m = c.maps[0]
    late = np.array(m.s_t) > a.rep.concentric.end_s + 0.02
    assert np.array(m.held)[late].all()  # nothing to match once the bar comes back down
    # the other way round the reference holds its highest point
    d = compare(b, [a], request(b, [a], "position"))
    assert np.array([y is not None for y in d.references[0].y]).mean() == pytest.approx(0.62, abs=0.02)
    assert d.maps[0].held[-1]
    # phase mode matches the shared part only
    p = compare(a, [b], request(a, [b], "phase"))
    r = arr(p.references[0].y)[np.array(p.grid) > 2]
    assert np.nanmax(r) == pytest.approx(0.62 * 0.55, abs=0.03)


def test_missing_eccentric_is_skipped():
    a, b = rep_slice(rec="a"), rep_slice(rec="b", seed=3)
    b = type(b)(
        **{
            **b.__dict__,
            "rep": b.rep.model_copy(
                update={"eccentric": None, "pause": None, "start_s": b.rep.concentric.start_s}
            ),
        }
    )
    for mode in MODES:
        c = compare(a, [b], request(a, [b], mode))
        assert c.differences.rom.value is not None
        assert c.maps[0].held[0]
    assert c.references[0].v[10] is None and c.subject.v[10] is not None


def test_units():
    m, blind = rep_slice(rec="a"), rep_slice(rec="b", calibrated=False)
    vague = rep_slice(rec="c", sigma_rel=0.08)
    assert compare(m, [rep_slice(rec="d")], request(m, [m], "position")).unit == "m"
    c = compare(m, [vague], request(m, [vague], "position"))
    assert vague.motion.scale.unit == "plate" and c.unit == "plate"
    assert max(arr(c.subject.y)) == pytest.approx(0.55 / 0.45, abs=0.03)
    assert max(arr(c.references[0].y)) == pytest.approx(0.55 / 0.45, abs=0.03)
    with pytest.raises(GhostCompareError) as e:
        compare(m, [blind], request(m, [blind], "position"))
    assert e.value.code == "no_common_unit" and "plate" in e.value.message
    twin = rep_slice(rec="b", rep=2, calibrated=False, seed=4)
    c = compare(twin, [blind], request(twin, [blind], "position"))
    assert c.unit == "px" and max(arr(c.subject.y)) == pytest.approx(0.55 * PX, rel=0.03)


def test_impossible_pairs():
    a = rep_slice(rec="a")
    d = rep_slice(rec="b", lift=Lift.deadlift)
    with pytest.raises(GhostCompareError) as e:
        compare(a, [d], request(a, [d], "real_time"))
    assert e.value.code == "different_lifts"
    with pytest.raises(GhostCompareError):
        compare(a, [a], request(a, [a], "real_time"))


def test_mirroring():
    a, b = rep_slice(rec="a", facing=1), rep_slice(rec="b", facing=-1, mirror=True, seed=5)
    c = compare(a, [b], request(a, [b], "position"))
    assert c.mirrored and channel(c, "horizontal").onset is None
    assert c.references[0].x[50] == pytest.approx(c.subject.x[50], abs=0.01)
    c = compare(a, [b], request(a, [b], "position", mirror_reference=False))
    assert not c.mirrored and channel(c, "horizontal").onset is not None
    blind = rep_slice(rec="b", mirror=True, seed=5)
    c = compare(a, [blind], request(a, [blind], "position"))
    assert not c.mirrored and any("side" in q for q in c.limits)


def test_joints():
    a, b = rep_slice(rec="a", facing=1, knee=120), rep_slice(rec="b", facing=-1, knee=100, seed=3)
    c = compare(a, [b], request(a, [b], "position"))
    knee = next(j for j in c.joints if j.name == "knee")
    assert knee.subject_deg[50] == pytest.approx(120, abs=1)
    assert knee.delta_deg[50] == pytest.approx(20, abs=1)
    assert knee.sigma_deg >= 7
    assert {j.name for j in c.joints} == {"knee", "hip", "torso", "elbow", "shoulder"}
    none = rep_slice(rec="b")
    assert compare(a, [none], request(a, [none], "position")).joints == []
