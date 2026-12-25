from __future__ import annotations

import json
import subprocess

import pytest

from second_attempt.ghost.service import ServiceError, ingest
from tests.ghost.service.conftest import ffmpeg, make_clip


def info(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-show_entries",
            "packet=pts_time,flags",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_served_file(tmp_path):
    src = make_clip(
        tmp_path / "a.mov",
        size="1920x1080",
        extra=("-metadata", "location=+51.5-0.1/", "-metadata", "title=secret", "-metadata:s:v", "rotate=0"),
    )
    ffmpeg(
        "-display_rotation",
        "90",
        "-i",
        src,
        "-c",
        "copy",
        "-movflags",
        "use_metadata_tags",
        "-metadata",
        "location=+51.5-0.1/",
        tmp_path / "b.mov",
    )
    pts = ingest.normalise(tmp_path / "b.mov", tmp_path / "out.mp4", max_duration_s=10)
    d = info(tmp_path / "out.mp4")
    assert [s["codec_type"] for s in d["streams"]] == ["video"]
    s = d["streams"][0]
    assert (s["codec_name"], s["pix_fmt"], s["width"], s["height"]) == ("h264", "yuv420p", 720, 1280)
    assert not s.get("side_data_list")
    blob = (tmp_path / "out.mp4").read_bytes()
    assert b"secret" not in blob and b"51.5" not in blob
    assert blob.index(b"moov") < blob.index(b"mdat")
    keys = [i for i, p in enumerate(d["packets"]) if "K" in p["flags"]]
    assert keys[0] == 0 and max(b - a for a, b in zip(keys, keys[1:] + [len(pts)], strict=True)) <= ingest.GOP
    assert len(pts) == 45 and pts[0] == 0 and pts[30] == pytest.approx(1.0, abs=1e-4)


def test_variable_frame_rate_timestamps_survive(tmp_path):
    make_clip(tmp_path / "a.mp4", seconds=2)
    ffmpeg(
        "-i",
        tmp_path / "a.mp4",
        "-an",
        "-vf",
        "select='not(eq(mod(n,7),3))',setpts=PTS+0.5/TB",
        "-fps_mode",
        "passthrough",
        tmp_path / "vfr.mkv",
    )
    pts = ingest.normalise(tmp_path / "vfr.mkv", tmp_path / "out.mp4", max_duration_s=10)
    want = [n / 30 for n in range(60) if n % 7 != 3]
    assert pts == pytest.approx(want, abs=1.1e-3)  # mkv itself rounds to 1 ms


def test_opencv_and_av_see_the_same_frames(tmp_path):
    av, cv2 = pytest.importorskip("av"), pytest.importorskip("cv2")
    make_clip(tmp_path / "a.mp4")
    pts = ingest.normalise(tmp_path / "a.mp4", tmp_path / "out.mp4", max_duration_s=10)
    with av.open(str(tmp_path / "out.mp4")) as c:
        assert [float(f.pts * f.time_base) for f in c.decode(video=0)] == pytest.approx(pts, abs=1e-6)
    cap, n = cv2.VideoCapture(str(tmp_path / "out.mp4")), 0
    while cap.read()[0]:
        n += 1
    assert n == len(pts)


def test_slow_motion_is_thinned_not_retimed(tmp_path):
    make_clip(tmp_path / "a.mp4", seconds=1, rate=240)
    pts = ingest.normalise(tmp_path / "a.mp4", tmp_path / "out.mp4", max_duration_s=10)
    assert 58 <= len(pts) <= 62 and pts[-1] == pytest.approx(1, abs=0.03)


def test_hdr_and_anamorphic(tmp_path):
    make_clip(
        tmp_path / "h.mp4",
        extra=(
            "-c:v",
            "libx265",
            "-pix_fmt",
            "yuv420p10le",
            "-x265-params",
            "log-level=1",
            "-color_primaries",
            "bt2020",
            "-color_trc",
            "arib-std-b67",
            "-colorspace",
            "bt2020nc",
        ),
    )
    ingest.normalise(tmp_path / "h.mp4", tmp_path / "out.mp4", max_duration_s=10)
    assert info(tmp_path / "out.mp4")["streams"][0]["pix_fmt"] == "yuv420p"
    make_clip(tmp_path / "s.mp4", extra=("-vf", "setsar=2"))
    ingest.normalise(tmp_path / "s.mp4", tmp_path / "out.mp4", max_duration_s=10)
    s = info(tmp_path / "out.mp4")["streams"][0]
    assert (s["width"], s["height"]) == (640, 240)


def refused(path, **kw):
    with pytest.raises(ServiceError) as e:
        ingest.probe(path, **{"max_duration_s": 10, **kw})
    return e.value.code


def test_rejects_what_is_not_a_video(tmp_path):
    secret = make_clip(tmp_path / "secret.mp4")
    (tmp_path / "text.mp4").write_text("hello")
    (tmp_path / "empty.mp4").write_bytes(b"")
    (tmp_path / "hls.mp4").write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:9\n#EXTINF:9,\nfile://{secret}\n")
    (tmp_path / "concat.mp4").write_text(f"ffconcat version 1.0\nfile {secret}\n")
    (tmp_path / "svg.mp4").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg"><image href="{secret}"/></svg>'
    )
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1", tmp_path / "audio.mp4")
    ffmpeg("-i", secret, "-frames:v", "1", tmp_path / "img.png")
    for name in ("text.mp4", "empty.mp4", "hls.mp4", "concat.mp4", "svg.mp4", "audio.mp4", "img.png"):
        assert refused(tmp_path / name) == "not_a_video", name
    assert refused(secret, max_duration_s=1) == "too_long"
    ffmpeg("-i", secret, "-an", "-c:v", "png", tmp_path / "png.mov")
    assert refused(tmp_path / "png.mov") == "unsupported_codec"


def test_lying_or_damaged_files(tmp_path):
    make_clip(tmp_path / "a.mp4", seconds=3, extra=("-movflags", "+faststart"))
    data = (tmp_path / "a.mp4").read_bytes()
    (tmp_path / "cut.mp4").write_bytes(data[: len(data) // 12])
    with pytest.raises(ServiceError):
        ingest.normalise(tmp_path / "cut.mp4", tmp_path / "out.mp4", max_duration_s=10)
    # a raw stream has no duration in its header: only the encoded result can tell
    ffmpeg(
        "-i",
        tmp_path / "a.mp4",
        "-an",
        "-c:v",
        "libx264",
        "-f",
        "matroska",
        "-live",
        "1",
        tmp_path / "live.mkv",
    )
    with pytest.raises(ServiceError) as e:
        ingest.normalise(tmp_path / "live.mkv", tmp_path / "out.mp4", max_duration_s=1)
    assert e.value.code == "too_long"
    assert not list(tmp_path.glob("*.tmp.*")) and not (tmp_path / "out.mp4").exists()
