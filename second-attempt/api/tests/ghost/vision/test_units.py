from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import Corrections
from second_attempt.ghost.vision import TrackOptions, get_detector, track_video
from second_attempt.ghost.vision.detectors import (
    MEAN,
    STD,
    ModelFileError,
    RfDetrPlateDetector,
    find_rfdetr,
    rfdetr_preprocess,
    verify_sha256,
)
from second_attempt.ghost.vision.options import default_model_dir
from second_attempt.ghost.vision.perspective import rectify
from second_attempt.ghost.vision.smoother import smooth


class FakeSession:
    def __init__(self, side, box, score):
        self.side, self.box, self.score, self.seen = side, box, score, None

    def get_inputs(self):
        return [SimpleNamespace(name="input", shape=[1, 3, self.side, self.side])]

    def run(self, names, feed):
        assert names == ["dets", "labels"]
        self.seen = feed["input"]
        dets, labels = np.zeros((1, 300, 4), np.float32), np.full((1, 300, 2), -9.0, np.float32)
        dets[0, 7] = self.box
        labels[0, 7, 0] = np.log(self.score / (1 - self.score))
        labels[0, 3, 1] = 5.0  # second slot is not the plate class
        return [dets, labels]


def test_rfdetr_decode_full_and_crop():
    full = FakeSession(576, (0.5, 0.25, 0.2, 0.1), 0.9)
    crop = FakeSession(320, (0.5, 0.5, 0.4, 0.4), 0.8)
    d = RfDetrPlateDetector(full, crop)
    img = np.zeros((400, 800, 3), np.uint8)
    [a] = d.detect(img)
    assert (a.cx, a.cy, a.rx, a.ry) == pytest.approx((399.5, 99.5, 80, 20))
    assert a.score == pytest.approx(0.9)
    [b] = d.detect(img, (100, 50, 300, 250))
    assert (b.cx, b.cy, b.rx) == pytest.approx((199.5, 149.5, 40))
    assert full.seen.shape == (1, 3, 576, 576) and crop.seen.shape == (1, 3, 320, 320)


def test_rfdetr_preprocess_is_rgb_imagenet():
    img = np.zeros((10, 20, 3), np.uint8)
    img[..., 0] = 255  # blue in BGR -> last channel
    x = rfdetr_preprocess(img, 32)
    assert x.dtype == np.float32
    assert x[0, :, 5, 5] == pytest.approx((np.array([0, 0, 1]) - MEAN) / STD, abs=1e-5)


def test_corrupt_weights_are_refused(tmp_path):
    for n in ("plate_retry_576.onnx", "plate_320.onnx"):
        (tmp_path / n).write_bytes(b"not a model")
    with pytest.raises(ModelFileError):
        verify_sha256(tmp_path / "plate_320.onnx")
    assert get_detector(TrackOptions(model_dir=tmp_path)).pretrained is False
    with pytest.raises(ModelFileError):
        get_detector(TrackOptions(detector="rfdetr", model_dir=tmp_path))


@pytest.mark.skipif(find_rfdetr(default_model_dir()) is None, reason="weights not downloaded")
def test_real_weights_load_and_stay_quiet_on_noise():
    d = get_detector(TrackOptions(detector="rfdetr"))
    img = np.random.default_rng(0).integers(0, 255, (320, 320, 3), np.uint8)
    assert all(q.score < 0.6 for q in d.detect(img, (0, 0, 320, 320)))


def test_smoother_uses_flow_and_widens_in_gaps():
    t = np.arange(90) / 30
    true = np.column_stack([np.zeros(90), 100 * np.sin(2 * t)])
    rng = np.random.default_rng(0)
    seen = [i for i in range(90) if not 40 <= i < 52]
    absolute = [[(*(true[i] + rng.normal(0, 1, 2)), 1.0)] if i in seen else [] for i in range(90)]
    rel = {i: (*(true[i + 1] - true[i] + rng.normal(0, 0.1, 2)), 0.1) for i in seen if i + 1 in seen}
    xy, sigma = smooth(t, absolute, rel, 600)
    err = np.hypot(*(xy - true).T)
    assert np.median(err[seen]) < 0.5
    assert sigma[46] > 3 * np.median(sigma[seen])
    assert err[46] < 3 * sigma[46] + 1


def test_smoother_sigma_matches_dense_inverse():
    t = np.cumsum([0.03, 0.05, 0.03, 0.04, 0.03, 0.03, 0.06, 0.03])
    absolute = [[(0.0, 0.0, 1.0)] if i in (0, 3, 7) else [] for i in range(8)]
    _, sigma = smooth(t, absolute, {}, 50)
    h1, h2 = np.diff(t)[:-1], np.diff(t)[1:]
    a = np.zeros((8, 8))
    for k in range(6):
        row = np.zeros(8)
        row[k : k + 3] = [2 / (h1[k] * (h1[k] + h2[k])), -2 / (h1[k] * h2[k]), 2 / (h2[k] * (h1[k] + h2[k]))]
        a += min((h1[k] + h2[k]) / 2 * 30, 1) / 2500 * np.outer(row, row)
    for i in (0, 3, 7):
        a[i, i] += 1
    assert sigma == pytest.approx(np.sqrt(np.diag(np.linalg.inv(a + 1e-9 * np.eye(8)))), rel=1e-3)


def test_small_squash_is_not_called_a_camera_angle():
    rng = np.random.default_rng(0)
    r = 80 + rng.normal(0, 0.5, (60, 1))
    rims = np.hstack([r * (0.985 + rng.normal(0, 0.01, (60, 1))), r, r])
    got = rectify(rims, np.empty((0, 2)), 0.45, Corrections(), True)
    assert not got.report.corrected


def test_quad_homography_restores_metres():
    quad = [(100, 100), (280, 120), (280, 380), (100, 420)]
    got = rectify(
        np.empty((0, 3)), np.empty((0, 2)), None, Corrections(quad=quad, quad_size_m=(1.0, 1.5)), True
    )
    p = got.apply(np.array(quad, float)) * got.calibration.metres_per_pixel
    assert np.hypot(*(p[1] - p[0])) == pytest.approx(1.0, rel=1e-3)
    assert np.hypot(*(p[3] - p[0])) == pytest.approx(1.5, rel=1e-3)
    assert got.report.method == "quad" and got.calibration.method == "manual"


def test_missing_pose_model_degrades(tmp_path):
    from .scene import render

    render(tmp_path / "c.mp4", n=15)
    g = track_video(
        tmp_path / "c.mp4", lift=Lift.squat, options=TrackOptions(detector="classical", model_dir=tmp_path)
    )
    assert g.pose_model is None and "no_pose" in [q.code for q in g.issues]
