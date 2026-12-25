import numpy as np
import pytest

from second_attempt.contracts import Lift, RepOutcome
from second_attempt.ghost.contracts import TrackState
from second_attempt.ghost.synth import Onset, make_rep, make_track


@pytest.mark.parametrize("lift", list(Lift))
@pytest.mark.parametrize("fail", [False, True])
def test_kinematics_consistent(lift, fail):
    r = make_rep(lift, fail=fail, seed=3)
    m = (r.t >= r.concentric.start_s) & (r.t <= r.concentric.end_s)
    assert np.allclose(np.gradient(r.y, r.t)[5:-5], r.vy[5:-5], atol=2e-2)
    assert r.vy[m][2:-2].min() > 0
    rise = np.ptp(r.y[m])
    if fail:
        assert r.outcome is RepOutcome.failed and 0.3 * r.rom_m < rise < 0.65 * r.rom_m
        assert r.y[-1] < 0.01
    else:
        assert rise == pytest.approx(r.rom_m, rel=0.01)
    v = r.vy[m]
    assert 0.2 < v.max() < 1.5


@pytest.mark.parametrize("channel,mag", [("velocity", -0.15), ("horizontal", 0.05), ("elapsed", 0.3)])
@pytest.mark.parametrize("lift", list(Lift))
def test_onset_is_where_it_says(lift, channel, mag):
    a = make_rep(lift, seed=1)
    b = make_rep(lift, seed=1, onset=Onset(height=0.4, channel=channel, magnitude=mag))
    k = int(round(b.onset_s * 1000))
    assert np.allclose(a.vy[: k - 1], b.vy[: k - 1], atol=1e-6)
    assert np.allclose(a.x[: k - 1], b.x[: k - 1], atol=1e-6)
    j = k + 200
    d = np.abs(a.x[j] - b.x[j]) if channel == "horizontal" else np.abs(a.vy[j] - b.vy[j])
    assert d > 0.02
    m = (b.t >= b.concentric.start_s) & (b.t <= b.concentric.end_s)
    assert np.ptp(b.y[m]) == pytest.approx(b.rom_m, rel=0.02)


def test_track_truth_and_flags():
    reps = [make_rep("squat", seed=1), make_rep("squat", fail=True, seed=2)]
    tr, truth = make_track(reps, occlusions=[(2.0, 2.4)], dropout=0.05, camera_shake_px=8, vfr=True, seed=4)
    assert len(tr.frames) == truth.t.size and len(truth.reps) == 2
    assert np.all(np.diff(truth.t) > 0)
    occ = [f for f in tr.frames if 2.0 <= f.t <= 2.4 and f.x is not None]
    assert occ and all(f.state is TrackState.predicted for f in occ)
    e = [
        np.hypot(f.x - p[0], f.y - p[1])
        for f, p, o in zip(tr.frames, truth.plate_px, truth.occluded, strict=True)
        if f.x is not None and not o
    ]
    assert np.median(e) < 1.5
    assert tr.model_validate_json(tr.model_dump_json()) == tr
    un, _ = make_track(reps[0], calibrated=False)
    assert un.calibration.metres_per_pixel is None
