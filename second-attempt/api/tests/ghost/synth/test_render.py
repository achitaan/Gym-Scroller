import subprocess

import cv2
import numpy as np
import pytest

from second_attempt.ghost.synth import make_rep, render_video


@pytest.mark.parametrize("yaw", [0, 40])
def test_truth_matches_pixels(tmp_path, yaw):
    """The steel hub is grey inside a red plate: its centroid has to sit on the stated centre."""
    p = tmp_path / "a.mp4"
    rep = make_rep("squat", ecc_s=0.5, con_s=0.6, pause_s=0.1)
    tr = render_video(rep, p, size=(360, 640), fps=15, yaw_deg=yaw, shake_px=4, noise=1, motion_blur=False)
    cap = cv2.VideoCapture(str(p))
    n, errs = 0, []
    while True:
        ok, im = cap.read()
        if not ok:
            break
        r = tr.radius_px[n]
        x, y = tr.plate_px[n]
        if tr.pose_px[n].shape != (33, 3):
            raise AssertionError
        # red rim pixels around the stated centre: symmetric when the centre is right
        yy, xx = np.mgrid[:640, :360]
        q = np.hypot((xx - x) / r[0], (yy - y) / r[1])
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        red = ((hsv[..., 0] < 8) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 130) & (hsv[..., 2] > 90)
        m = red & (q > 0.8) & (q < 1.15)
        cx, cy = (xx[m].min() + xx[m].max()) / 2, (yy[m].min() + yy[m].max()) / 2
        errs.append(np.hypot(cx - x, cy - y))
        n += 1
    assert n == tr.t.size
    assert np.median(errs) < 2.0
    if yaw:
        assert tr.radius_px[0, 0] < 0.85 * tr.radius_px[0, 1]


def test_occlusion_and_container(tmp_path):
    p = tmp_path / "b.mp4"
    rep = make_rep("deadlift", ecc_s=0.5, con_s=0.8, pause_s=0.1)
    tr = render_video(rep, p, size=(360, 640), fps=15, yaw_deg=30, occlusions=[(0.8, 1.2)])
    hidden = tr.t[tr.occluded]
    assert hidden.size and 0.65 < hidden.min() < 0.95 and 1.05 < hidden.max() < 1.35
    info = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "stream=codec_name,pix_fmt,width,height",
            "-of",
            "csv=p=0",
            str(p),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert info == "h264,360,640,yuv420p"
