import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from second_attempt.vision import ingest  # noqa: E402


def write_clip(path, side: int, frames: int) -> None:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (side, side))
    assert writer.isOpened()
    for _ in range(frames):
        writer.write(np.zeros((side, side, 3), np.uint8))
    writer.release()


def test_playlist_cannot_point_at_another_file(tmp_path):
    write_clip(tmp_path / "other.mp4", 64, 3)
    assert ingest.probe(tmp_path / "other.mp4").width == 64
    playlist = tmp_path / "upload.mp4"
    playlist.write_text("ffconcat version 1.0\nfile other.mp4\n")
    with pytest.raises(ingest.VideoError, match="MP4, MOV or WebM"):
        ingest.probe(playlist)


def test_oversized_frame_is_refused_before_it_is_unpacked(tmp_path, monkeypatch):
    clip = tmp_path / "a.mp4"
    write_clip(clip, 128, 2)
    monkeypatch.setattr(ingest, "MAX_SIDE_PX", 100)
    with pytest.raises(ingest.VideoError, match="larger than 100 pixels"):
        ingest._open(clip, ingest.MAX_BYTES)        # no frame is read here


def test_frame_count_is_bounded(tmp_path, monkeypatch):
    clip = tmp_path / "a.mp4"
    write_clip(clip, 64, 12)
    monkeypatch.setattr(ingest, "MAX_SOURCE_FRAMES", 10)
    with pytest.raises(ingest.VideoError, match="too many frames"):
        list(ingest.iter_frames(clip))
