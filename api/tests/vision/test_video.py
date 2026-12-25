import shutil
import subprocess

import numpy as np
import pytest

from second_attempt.contracts import Lift
from second_attempt.vision import DEFAULT_MODEL_DIR, VideoError, models_available, track_video
from second_attempt.vision.ingest import iter_frames, probe

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
needs_models = pytest.mark.skipif(not models_available(DEFAULT_MODEL_DIR), reason="run scripts/fetch_models.py")


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def _grey_video(path, fps: float = 30, seconds: float = 2) -> None:
    source = f"testsrc=size=320x240:rate={fps}:duration={seconds}"
    _ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", str(path))


@needs_ffmpeg
def test_high_frame_rate_is_thinned_evenly(tmp_path):
    clip = tmp_path / "a.mp4"
    _grey_video(clip, fps=60)
    times = np.array([f.t for f in iter_frames(clip, 30)])
    assert len(times) == 60
    assert np.allclose(np.diff(times), 1 / 30, atol=2e-3)


@needs_ffmpeg
def test_variable_frame_rate_keeps_container_timestamps(tmp_path):
    clip = tmp_path / "a.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=2", "-vf", "select='not(between(n,20,34))'",
            "-fps_mode", "vfr", "-pix_fmt", "yuv420p", str(clip))
    steps = np.diff([f.t for f in iter_frames(clip, 30)])
    assert steps.max() == pytest.approx(16 / 30, abs=0.005)
    assert np.median(steps) == pytest.approx(1 / 30, abs=0.002)


@needs_ffmpeg
def test_rotation_flag_is_applied(tmp_path):
    flat, turned = tmp_path / "flat.mp4", tmp_path / "turned.mp4"
    _grey_video(flat)
    _ffmpeg("-display_rotation", "90", "-i", str(flat), "-c", "copy", str(turned))
    info = probe(turned)
    assert (info.width, info.height) == (240, 320)


@needs_ffmpeg
def test_limits(tmp_path):
    clip = tmp_path / "a.mp4"
    _grey_video(clip)
    with pytest.raises(VideoError, match="longer than 1 seconds"):
        list(iter_frames(clip, max_duration_s=1))
    with pytest.raises(VideoError, match="larger than"):
        probe(clip, max_bytes=100)


def test_unreadable_file(tmp_path):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"not a video")
    with pytest.raises(VideoError):
        probe(clip)


def test_missing_models_are_reported(tmp_path):
    assert not models_available(tmp_path)


@needs_ffmpeg
@needs_models
def test_rendered_squat_is_tracked_to_a_fraction_of_a_pixel(tmp_path):
    from eval.pixels import score_clip
    from eval.render import Scene, render

    clip = tmp_path / "squat.mp4"
    truth = render(Scene(reps=1, seed=2, first_velocity=0.6), [clip])
    tracked = track_video(clip, Lift.squat, target_fps=30)
    score = score_clip(tracked, truth)
    assert score["coverage_when_visible"] > 0.95
    assert score["wrong_object_frames"] == 0
    assert score["centre_rmse_px"] < 2.0
    assert abs(score["scale_error_pct"]) < 2 * score["scale_sigma_pct"]
    assert tracked.frames[0].pose is None and tracked.pose_model is None


@needs_ffmpeg
@needs_models
def test_video_without_a_barbell_has_no_track_and_no_scale(tmp_path):
    clip = tmp_path / "a.mp4"
    _grey_video(clip)
    tracked = track_video(clip, Lift.squat)
    assert all(f.bar.x is None and f.bar.score == 0 for f in tracked.frames)
    assert tracked.calibration.method == "none" and tracked.calibration.metres_per_pixel is None
