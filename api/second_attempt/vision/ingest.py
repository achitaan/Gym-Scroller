"""Video decoding: bounded, upright, with the timestamps the container really carries."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MAX_BYTES = 200 * 1024 * 1024
MAX_DURATION_S = 120.0            # a set of ten with a long walkout fits; 7200 frames at 60 fps is the contract limit
MAX_FPS = 60.0
MAX_SIDE_PX = 4096
MAX_SOURCE_FRAMES = 28_800        # 120 seconds at 240 fps, the fastest slow motion phones record
WORKING_SIDE_PX = 1280            # tracking above this costs time without improving the centre


# FFmpeg also opens playlists, whose text can point it at other files on this server.
QUICKTIME_ATOMS = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}
EBML = b"\x1a\x45\xdf\xa3"        # WebM and Matroska


class VideoError(ValueError):
    """The file cannot be analysed. The message is meant for the user."""


@dataclass(frozen=True)
class VideoInfo:
    width: int                    # upright, source pixels
    height: int
    fps: float


@dataclass(frozen=True)
class Frame:
    index: int                    # position in the source stream
    t: float
    image: np.ndarray             # BGR, upright, at working scale
    scale: float                  # working pixels per source pixel


def _open(path: Path, max_bytes: int) -> cv2.VideoCapture:
    if not path.is_file():
        raise VideoError("The video file is missing.")
    if path.stat().st_size > max_bytes:
        raise VideoError(f"The video is larger than {max_bytes // (1024 * 1024)} MB. Trim it to the set.")
    with path.open("rb") as file:
        head = file.read(8)
    if head[4:] not in QUICKTIME_ATOMS and head[:4] != EBML:
        raise VideoError("This file could not be read as a video. Use an MP4, MOV or WebM file.")
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    if not capture.isOpened():
        capture.release()
        raise VideoError("This file could not be read as a video.")
    # Before the first frame is unpacked: a tiny file can hold a frame that needs gigabytes.
    if max(capture.get(cv2.CAP_PROP_FRAME_WIDTH), capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) > MAX_SIDE_PX:
        capture.release()
        raise VideoError(f"The video is larger than {MAX_SIDE_PX} pixels on one side. Export it at 1080p.")
    capture.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
    return capture


def probe(path: str | Path, max_bytes: int = MAX_BYTES) -> VideoInfo:
    capture = _open(Path(path), max_bytes)
    try:
        ok, image = capture.read()
        if not ok:
            raise VideoError("This video has no readable frames.")
        height, width = image.shape[:2]
        fps = float(capture.get(cv2.CAP_PROP_FPS))
    finally:
        capture.release()
    return VideoInfo(width, height, fps if np.isfinite(fps) and fps > 0 else 0.0)


def iter_frames(path: str | Path, target_fps: float = 30.0, *, max_bytes: int = MAX_BYTES,
                max_duration_s: float = MAX_DURATION_S) -> Iterator[Frame]:
    """Yield frames thinned to at most ``target_fps``. Timestamps start at zero and strictly increase."""
    if not 0 < target_fps <= MAX_FPS:
        raise ValueError(f"target_fps must be within (0, {MAX_FPS}]")
    capture = _open(Path(path), max_bytes)
    period = 1.0 / target_fps
    first: float | None = None
    last, due, index = -1.0, 0.0, -1
    try:
        while capture.grab():
            index += 1
            if index >= MAX_SOURCE_FRAMES:
                raise VideoError("The video has too many frames. Trim it to the set.")
            stamp = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
            first = stamp if first is None else first
            t = stamp - first
            if t <= last:
                continue
            if t > max_duration_s:
                raise VideoError(f"The video is longer than {max_duration_s:.0f} seconds. Trim it to the set.")
            if t < due - 0.25 * period:
                continue
            ok, image = capture.retrieve()
            if not ok:
                continue
            last = t
            due = max(due + period, t + 0.5 * period)
            scale = min(1.0, WORKING_SIDE_PX / max(image.shape[:2]))
            if scale < 1:
                image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            yield Frame(index, t, image, scale)
    finally:
        capture.release()
