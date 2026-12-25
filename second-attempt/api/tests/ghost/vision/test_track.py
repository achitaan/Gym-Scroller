from __future__ import annotations

import numpy as np
import pytest

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import OBSERVED, Corrections, TrackCorrection, TrackState
from second_attempt.ghost.vision import TrackOptions, probe_video, track_video

from .scene import render

OPTS = TrackOptions(detector="classical", pose=False)


def run(path, opts=OPTS, **kw):
    return track_video(path, lift=Lift.squat, options=opts, **kw)


def error(track, truth):
    xy = np.array([(np.nan, np.nan) if f.x is None else (f.x, f.y) for f in track.frames])
    return np.hypot(*(xy - truth).T)


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    path = tmp_path_factory.mktemp("clip") / "clean.mp4"
    return path, render(path)


def test_clean_clip_is_subpixel_and_ignores_the_stored_plate(clean):
    path, truth = clean
    seen = []
    g = run(path, progress=seen.append)
    e = error(g, truth)
    assert len(g.frames) == 75
    assert g.coverage == 1.0
    assert np.median(e) < 0.5
    assert np.percentile(e, 95) < 1.2
    assert g.calibration.metres_per_pixel == pytest.approx(0.45 / 96, rel=0.03)
    assert 0.01 <= g.calibration.sigma_rel < 0.05
    assert not g.camera.compensated
    assert g.review == []
    assert seen == sorted(seen) and seen[-1] == 1.0


def test_unknown_plate_gives_no_scale(clean):
    g = run(clean[0], plate_diameter_m=None)
    assert g.calibration.method == "none" and g.calibration.metres_per_pixel is None
    assert "no_scale" in [q.code for q in g.issues]


def test_occlusion_is_predicted_then_recovered(tmp_path):
    truth = render(tmp_path / "o.mp4", occlude=(30, 44))
    g = run(tmp_path / "o.mp4")
    e = error(g, truth)
    hidden = [g.frames[i] for i in range(31, 44)]
    assert all(f.state not in OBSERVED for f in hidden)
    before = np.median([f.sigma_px for f in g.frames[:28]])
    assert g.frames[37].sigma_px > 3 * before
    assert max(f.score for f in hidden) <= 0.25
    assert all(f.state in OBSERVED for f in g.frames[50:])
    assert np.median(e[50:]) < 1.0
    assert any(r.start_i <= 37 <= r.end_i and r.reason == "occluded" for r in g.review)


def test_pan_is_removed_from_the_stabilised_path_only(tmp_path):
    truth = render(tmp_path / "p.mp4", pan=25)
    still = render(tmp_path / "s.mp4", pan=0)
    g = run(tmp_path / "p.mp4")
    assert np.median(error(g, truth)) < 1.0
    assert g.camera.compensated and g.camera.max_shift_px == pytest.approx(25, abs=4)
    c = np.array([(f.cx, f.cy) for f in g.frames])
    residual = (c - c[0]) - (still - still[0])
    assert np.percentile(np.hypot(*residual.T), 95) < 1.5


def test_yaw_is_measured_and_horizontal_corrected(tmp_path):
    render(tmp_path / "y.mp4", yaw=28)
    g = run(tmp_path / "y.mp4")
    assert g.perspective.method == "ellipse"
    assert g.perspective.yaw_deg == pytest.approx(28, abs=4)
    x = np.array([f.x for f in g.frames])
    cx = np.array([f.cx for f in g.frames])
    assert np.ptp(cx) / np.ptp(x) == pytest.approx(1 / np.cos(np.radians(28)), rel=0.05)
    assert g.calibration.metres_per_pixel == pytest.approx(0.45 / 96, rel=0.03)


def test_static_post_does_not_capture_the_track(tmp_path):
    truth = render(tmp_path / "post.mp4", post=True)
    e = error(run(tmp_path / "post.mp4"), truth)
    assert np.nanmedian(e) < 1.5 and np.nanpercentile(e, 95) < 5


def test_variable_frame_rate_keeps_true_timestamps(tmp_path):
    gaps = np.where(np.arange(60) % 3 == 0, 0.05, 1 / 30)
    times = np.cumsum(gaps) - gaps[0]
    render(tmp_path / "v.mp4", n=60, times=times)
    g = run(tmp_path / "v.mp4")
    assert np.allclose([f.t for f in g.frames], times, atol=2e-4)
    assert probe_video(tmp_path / "v.mp4").duration_s == pytest.approx(times[-1], abs=0.06)


def test_clicks_are_hard_anchors_and_lost_spans_are_obeyed(clean):
    path, truth = clean
    pts = [TrackCorrection(i=i, x=float(truth[i, 0]), y=float(truth[i, 1])) for i in (10, 60)]
    g = run(path, corrections=Corrections(points=pts, lost_spans=[(30, 36)]))
    for i in (10, 60):
        assert g.frames[i].state is TrackState.manual
        assert np.hypot(g.frames[i].x - truth[i, 0], g.frames[i].y - truth[i, 1]) < 1
        assert g.frames[i].sigma_px <= 1.0
    assert all(f.state is TrackState.lost and f.x is None for f in g.frames[30:37])
    assert np.nanmedian(error(g, truth)) < 1


def test_click_on_the_other_plate_tracks_that_plate(clean):
    path, _ = clean
    g = run(
        path, corrections=Corrections(points=[TrackCorrection(i=5, x=0.14 * 360, y=0.8 * 640, radius=43)])
    )
    y = np.array([f.y for f in g.frames if f.y is not None])
    assert np.ptp(y) < 3 and abs(np.median(y) - 512) < 3


def test_no_plate_blocks_instead_of_guessing(tmp_path):
    import av

    with av.open(str(tmp_path / "e.mp4"), "w") as out:
        s = out.add_stream("libx264", rate=30)
        c = s.codec_context
        c.width, c.height, c.pix_fmt = 320, 240, "yuv420p"
        for _ in range(20):
            out.mux(
                s.encode(av.VideoFrame.from_ndarray(np.full((240, 320, 3), 90, np.uint8), format="bgr24"))
            )
        out.mux(s.encode())
    g = run(tmp_path / "e.mp4")
    assert g.coverage == 0 and all(f.x is None and f.state is TrackState.lost for f in g.frames)
    assert any(q.severity == "blocking" for q in g.issues) and g.review
