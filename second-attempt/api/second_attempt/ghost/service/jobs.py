"""One background worker. The database is the queue, so nothing is lost when the process stops.

A file lock makes sure only one process works on a data directory, even with several web workers.
"""

from __future__ import annotations

import fcntl
import logging
import threading
import time
from typing import IO, TYPE_CHECKING

from second_attempt.ghost.contracts import GhostTrack
from second_attempt.ghost.service import ingest
from second_attempt.ghost.service.errors import Cancelled, ServiceError
from second_attempt.ghost.service.store import Row, Store

if TYPE_CHECKING:
    from second_attempt.ghost.service.app import Pipeline

log = logging.getLogger(__name__)
PTS_TOLERANCE_S = 1e-3


class Worker:
    def __init__(self, store: Store, pipeline: Pipeline, *, max_duration_s: float) -> None:
        self.store, self.pipeline, self.max_duration_s = store, pipeline, max_duration_s
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()

    def start(self) -> None:
        with self._start_lock:
            if self._thread is None:
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, name="ghost-worker", daemon=True)
                self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 10) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    def _acquire(self) -> IO[str] | None:
        f = (self.store.root / "worker.lock").open("w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            f.close()
            return None

    def _loop(self) -> None:
        lock = None
        while not self._stop.is_set() and (lock := self._acquire()) is None:
            self._stop.wait(1)
        if lock is None:
            return
        with lock:
            self.store.recover()
            while not self._stop.is_set():
                try:
                    if not self.run_once():
                        self._wake.wait(1)  # another process may queue work: poll too
                        self._wake.clear()
                except Exception:
                    log.exception("ghost worker error")
                    self._stop.wait(1)

    def run_once(self) -> bool:
        row = self.store.claim()
        if row is None:
            return False
        try:
            self._process(row)
        except Cancelled:
            if self.store.version(row.owner, row.id) is None:
                self.store.remove_files(self.store.dir(row.owner, row.id))
        except ServiceError as e:
            self._fail(row, e.message)
        except Exception:
            log.exception("processing %s failed", row.id)
            self._fail(
                row,
                "Something went wrong while analysing this video. Mark the bar by hand to try "
                "again, or upload a clip with the plate clearly visible from the side.",
            )
        return True

    def _fail(self, row: Row, message: str) -> None:
        current = self.store.fail(row, message)
        d = self.store.dir(row.owner, row.id)
        if current and not (d / "video.mp4").exists():  # ingest failed for good
            self.store.drop_originals(d)

    def _ticker(self, row: Row, lo: float, hi: float):
        last = 0.0

        def tick(p: float) -> None:
            nonlocal last
            if self._stop.is_set():
                raise Cancelled  # stays "processing"; recover() requeues it
            now = time.monotonic()
            if now - last > 0.25:
                last = now
                self.store.progress(row, lo + (hi - lo) * min(max(float(p), 0.0), 1.0))

        return tick

    def _process(self, row: Row) -> None:
        s, need = self.store, row.need or "segment"
        d = s.dir(row.owner, row.id)
        meta, corr = row.recording.meta, row.recording.corrections
        diameter = corr.plate_diameter_m or meta.plate_diameter_m
        video = d / "video.mp4"

        if need == "render":
            self.pipeline.render_demo(row.demo_key, d / "render.mp4")
            (d / "render.mp4").replace(d / "upload.bin")
            s.advance(row, need := "ingest")
        if need == "ingest":
            if not (d / "upload.bin").exists():
                raise ServiceError(409, "no_upload", "The original file is gone. Upload the clip again.")
            pts = ingest.normalise(
                d / "upload.bin", video, max_duration_s=self.max_duration_s, tick=self._ticker(row, 0.0, 0.2)
            )
            ingest.poster(video, d / "poster.jpg", pts[len(pts) // 3])
            s.advance(row, need := "track", self.pipeline.probe_video(video))
            s.drop_originals(d)
        s.progress(row, 0.2)

        track: GhostTrack | None = None
        if need == "segment" and row.analysis_version is not None:
            track = self.pipeline.recalibrate(s.load_track(row), diameter)
        if track is None:
            track = self.pipeline.track(video, meta.lift, corr, diameter, self._ticker(row, 0.2, 0.95))
            check_timestamps(track, ingest.served_pts(video))
        s.progress(row, 0.95)
        motion = self.pipeline.motion(track)
        reps = self.pipeline.segment(track, motion, meta.lift, corr, meta.outcome)
        s.finish(row, track, motion, reps)


def check_timestamps(track: GhostTrack, pts: list[float]) -> None:
    """Overlay and ghost playback are only right if tracking saw exactly the frames we serve."""
    ok = len(track.frames) == len(pts) and all(
        f.i == i and abs(f.t - t) <= PTS_TOLERANCE_S
        for i, (f, t) in enumerate(zip(track.frames, pts, strict=True))
    )
    if not ok:
        log.error(
            "track has %d frames, served file has %d, or timestamps differ", len(track.frames), len(pts)
        )
        raise ServiceError(
            500,
            "frame_mismatch",
            "The analysed frames do not line up with the video, so nothing "
            "was saved. Export the clip again as MP4 and re-upload it.",
        )
