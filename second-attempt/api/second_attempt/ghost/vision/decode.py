"""Decoding with true per-frame PTS, and a disk-backed store of analysis-size frames.

Tracking needs random access (it runs outwards, in both time directions, from its anchors). Holding
the clip in RAM is not an option on a small server, so one sequential decode spools JPEGs of the
downscaled frames to a temporary file, which is deleted on close.
"""

from __future__ import annotations

import tempfile
from collections import OrderedDict
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from second_attempt.contracts import VideoMeta


class VideoError(ValueError):
    """The file cannot be analysed; the message is user-readable."""


def _open(path: str | Path):
    try:
        container = av.open(str(path))
    except (OSError, ValueError) as exc:  # av errors derive from these
        raise VideoError(f"Could not open the video: {exc}") from exc
    if not container.streams.video:
        container.close()
        raise VideoError("The file has no video stream.")
    stream = container.streams.video[0]
    stream.codec_context.thread_type = "AUTO"
    return container, stream


def _upright(img: np.ndarray, rotation: int) -> np.ndarray:
    """Apply display-matrix rotation (counter-clockwise degrees, as PyAV reports it)."""
    k = round((rotation % 360) / 90) % 4
    return np.ascontiguousarray(np.rot90(img, k)) if k else img


def iter_frames(
    path: str | Path, max_side: int | None = None
) -> Iterator[tuple[float, np.ndarray, int, int]]:
    """Yield (pts seconds, upright BGR at analysis size, full width, full height), one frame at a time."""
    container, stream = _open(path)
    base = stream.time_base or Fraction(1, 1000)
    step = float(1 / stream.average_rate) if stream.average_rate else 1 / 30
    last: float | None = None
    try:
        for frame in container.decode(stream):
            if frame.pts is not None:
                t = float(frame.pts * base)
            else:  # no timestamp in the container: best available guess
                t = 0.0 if last is None else last + step
            if last is not None and t <= last:  # duplicated PTS: keep the frame index, keep t increasing
                t = last + 1e-4
            last = t
            w, h = frame.width, frame.height
            scale = min(1.0, max_side / max(w, h)) if max_side else 1.0
            img = frame.to_ndarray(format="bgr24", width=round(w * scale), height=round(h * scale))
            rot = int(frame.rotation or 0)
            if round((rot % 360) / 90) % 2:
                w, h = h, w
            yield t, _upright(img, rot), w, h
    except av.error.FFmpegError as exc:
        if last is None:
            raise VideoError(f"Could not decode the video: {exc}") from exc
        # a truncated tail: analyse what was readable
    finally:
        container.close()


def probe_video(path: str | Path) -> VideoMeta:
    """Size (after rotation), frame rate and duration from packets; decodes one frame only."""
    container, stream = _open(path)
    try:
        frame = next(container.decode(stream), None)
        if frame is None:
            raise VideoError("The video has no decodable frames.")
        w, h = frame.width, frame.height
        if round((int(frame.rotation or 0) % 360) / 90) % 2:
            w, h = h, w
        container.seek(0)
        base = float(stream.time_base or Fraction(1, 1000))
        pts = sorted(p.pts * base for p in container.demux(stream) if p.pts is not None)
    except av.error.FFmpegError as exc:
        raise VideoError(f"Could not decode the video: {exc}") from exc
    finally:
        container.close()
    return _meta(w, h, pts)


def _meta(w: int, h: int, t: list[float]) -> VideoMeta:
    span = t[-1] - t[0] if len(t) > 1 else 0.0
    fps = (len(t) - 1) / span if span > 0 else 0.0
    return VideoMeta(
        width=w, height=h, fps=fps, duration_s=span + (1 / fps if fps else 0.0), analysed_fps=fps
    )


class FrameStore:
    """Random access to analysis-size frames, bounded RAM."""

    def __init__(self, path: str | Path, max_side: int, on_frame=None, cache: int = 8):
        self._file = tempfile.TemporaryFile(prefix="ghost-frames-")
        self._index: list[tuple[int, int]] = []
        self.t: list[float] = []
        self._bgr: OrderedDict[int, np.ndarray] = OrderedDict()
        self._gray: OrderedDict[int, np.ndarray] = OrderedDict()
        self._cache = cache
        self.full_w = self.full_h = self.w = self.h = 0
        try:
            for t, img, fw, fh in iter_frames(path, max_side):
                if not self.t:
                    self.full_w, self.full_h = fw, fh
                    self.h, self.w = img.shape[:2]
                elif img.shape[:2] != (self.h, self.w):  # mid-stream size change
                    img = cv2.resize(img, (self.w, self.h))
                data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
                self._index.append((self._file.tell(), len(data)))
                self._file.write(data)
                self.t.append(t)
                if on_frame is not None:
                    on_frame(len(self.t))
        except BaseException:
            self.close()
            raise
        if not self.t:
            self.close()
            raise VideoError("The video has no decodable frames.")

    def __len__(self) -> int:
        return len(self.t)

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> FrameStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def bgr(self, i: int) -> np.ndarray:
        img = self._bgr.get(i)
        if img is None:
            off, size = self._index[i]
            self._file.seek(off)
            img = cv2.imdecode(np.frombuffer(self._file.read(size), np.uint8), cv2.IMREAD_COLOR)
            self._put(self._bgr, i, img)
        return img

    def gray(self, i: int) -> np.ndarray:
        img = self._gray.get(i)
        if img is None:
            img = cv2.cvtColor(self.bgr(i), cv2.COLOR_BGR2GRAY)
            self._put(self._gray, i, img)
        return img

    def _put(self, cache: OrderedDict, i: int, img: np.ndarray) -> None:
        cache[i] = img
        while len(cache) > self._cache:
            cache.popitem(last=False)

    # analysis px <-> full-resolution px (pixel centres at integers in both)
    @property
    def scale(self) -> float:
        return self.full_w / self.w

    def to_full(self, v: float) -> float:
        return (v + 0.5) * self.scale - 0.5

    def to_small(self, v: float) -> float:
        return (v + 0.5) / self.scale - 0.5

    def meta(self) -> VideoMeta:
        return _meta(self.full_w, self.full_h, self.t)
