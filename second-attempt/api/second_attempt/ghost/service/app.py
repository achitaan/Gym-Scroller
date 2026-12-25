"""Everything the HTTP layer calls. Vision, motion and sync are imported lazily behind ``Pipeline``."""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import date
from pathlib import Path

from second_attempt.contracts import Calibration, Lift, QualityIssue, RepOutcome, VideoMeta
from second_attempt.ghost.contracts import (
    CompareRequest,
    Comparison,
    Corrections,
    GhostRep,
    GhostTrack,
    MotionSeries,
    Recording,
    RecordingAnalysis,
    RecordingMeta,
    RecordingStatus,
    RepRef,
    Suggestion,
)
from second_attempt.ghost.service import demo, ingest
from second_attempt.ghost.service.errors import ServiceError
from second_attempt.ghost.service.jobs import Worker
from second_attempt.ghost.service.store import Row, Store
from second_attempt.ghost.service.suggest import Item, suggest

log = logging.getLogger(__name__)
DONE = {RecordingStatus.ready, RecordingStatus.needs_review}
MB = 1 << 20
MAX_POINTS, MAX_REPS, MAX_SPANS, MAX_ID = 2000, 200, 200, 200
Part = tuple[Row, GhostTrack, MotionSeries, GhostRep]


def _is_quad(q: list[tuple[float, float]]) -> bool:
    """Convex, clockwise on screen, and every corner spans a triangle of at least 50 square pixels."""
    corners = [(q[i - 1], q[i], q[(i + 1) % 4]) for i in range(4)]
    return all(
        (b[0] - a[0]) * (d[1] - b[1]) - (b[1] - a[1]) * (d[0] - b[0]) >= 100 for a, b, d in corners
    )


class Pipeline:
    """The computing modules. Tests substitute a fake."""

    def probe_video(self, path: Path) -> VideoMeta:
        from second_attempt.ghost.vision import probe_video

        return probe_video(path)

    def track(
        self,
        path: Path,
        lift: Lift,
        corrections: Corrections,
        plate_diameter_m: float | None,
        progress: Callable[[float], None],
    ) -> GhostTrack:
        from second_attempt.ghost.vision import track_video

        return track_video(
            path, lift=lift, corrections=corrections, plate_diameter_m=plate_diameter_m, progress=progress
        )

    def recalibrate(self, track: GhostTrack, plate_diameter_m: float | None) -> GhostTrack | None:
        """The same track with another plate size, or None when only a new tracking run can answer."""
        cal = track.calibration
        if cal.method == "manual" or cal.plate_diameter_m == plate_diameter_m:
            return track  # scale came from the user's rectangle, or is unchanged
        if cal.method != "plate_diameter" or not cal.metres_per_pixel or not cal.plate_diameter_m:
            return None  # its size in pixels was not kept: measure it again
        if plate_diameter_m is None:  # motion then falls back to plate diameters
            why = "The plate diameter is unknown, so distances are not shown in metres."
            issues = [*track.issues, QualityIssue(code="no_scale", severity="info", message=why)]
            none = Calibration(method="none", plate_diameter_m=None)
            return track.model_copy(update={"calibration": none, "issues": issues})
        k = plate_diameter_m / cal.plate_diameter_m
        cal = cal.model_copy(
            update={"metres_per_pixel": cal.metres_per_pixel * k, "plate_diameter_m": plate_diameter_m}
        )
        return track.model_copy(update={"calibration": cal})

    def motion(self, track: GhostTrack) -> MotionSeries:
        from second_attempt.ghost.motion import build_motion

        return build_motion(track)

    def segment(
        self,
        track: GhostTrack,
        motion: MotionSeries,
        lift: Lift,
        corrections: Corrections,
        outcome: RepOutcome | None,
    ) -> list[GhostRep]:
        from second_attempt.ghost.motion import segment

        return segment(track, motion, lift, corrections, outcome)

    def compare(self, subject: Part, references: list[Part], request: CompareRequest) -> Comparison:
        from second_attempt.ghost.sync import RepSlice, compare

        def cut(part: Part) -> RepSlice:
            row, track, motion, rep = part
            m = row.recording.meta
            return RepSlice(
                ref=RepRef(recording_id=row.id, rep=rep.index),
                label=f"{m.label} · rep {rep.index}",
                lift=m.lift,
                load_kg=m.load_kg,
                track=track,
                motion=motion,
                rep=rep,
            )

        return compare(cut(subject), [cut(r) for r in references], request)

    def render_demo(self, key: str, path: Path) -> None:
        demo.render(key, path)

    def demo_available(self) -> bool:
        try:
            return importlib.util.find_spec("second_attempt.ghost.synth.render") is not None
        except ModuleNotFoundError:
            return False

    def detector(self) -> dict:
        try:
            from second_attempt.ghost.vision import get_detector

            det = get_detector()
            return {
                "name": getattr(det, "name", type(det).__name__),
                "pretrained": bool(getattr(det, "pretrained", False)),
                "note": getattr(det, "note", "") or "",
            }
        except Exception as e:
            log.warning("detector unavailable: %s", e)
            return {"name": "none", "pretrained": False, "note": "The plate detector could not be loaded."}

    def pose_available(self) -> bool:
        return importlib.util.find_spec("mediapipe") is not None


def _finite(value: object) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(map(_finite, value.values()))
    return all(map(_finite, value)) if isinstance(value, (list, tuple)) else True


class LRU:
    def __init__(self, size: int) -> None:
        self.size, self._d, self._lock = size, OrderedDict(), threading.Lock()

    def get(self, key, make: Callable):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
        value = make()
        with self._lock:
            self._d[key] = value
            while len(self._d) > self.size:
                self._d.popitem(last=False)
        return value

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


class GhostService:
    def __init__(
        self,
        store: Store | None = None,
        pipeline: Pipeline | None = None,
        *,
        max_upload_bytes: int | None = None,
        max_duration_s: float | None = None,
        max_recordings: int | None = None,
        start_worker: bool = True,
    ) -> None:
        env = os.environ.get
        self.store = store or Store()
        self.pipeline = pipeline or Pipeline()
        self.max_upload_bytes = max_upload_bytes or int(env("GHOST_MAX_UPLOAD_MB", "500")) * MB
        self.max_duration_s = max_duration_s or float(env("GHOST_MAX_DURATION_S", "120"))
        self.max_recordings = max_recordings or int(env("GHOST_MAX_RECORDINGS", "1000"))
        self.worker = Worker(self.store, self.pipeline, max_duration_s=self.max_duration_s)
        self._parts, self._reps, self._comparisons = LRU(12), LRU(256), LRU(64)
        self._health: dict | None = None
        if start_worker:
            self.worker.start()

    def close(self) -> None:
        self.worker.stop()

    # ---------- recordings ----------
    def health(self, owner: str) -> dict:
        parts = self._health or {"detector": self.pipeline.detector(), "pose": self.pipeline.pose_available()}
        if parts["detector"]["name"] != "none":
            self._health = parts  # keep retrying until a detector loads
        have = {r.demo_key for r in self.store.list(owner) if r.recording.status in DONE}
        return {"ok": True, **parts, "demo_loaded": have >= set(demo.BY_KEY)}

    def list(self, owner: str) -> list[Recording]:
        return [r.recording for r in self.store.list(owner)]

    def get(self, owner: str, rec_id: str) -> Recording:
        return self.store.get(owner, rec_id).recording

    def add(self, owner: str, meta: RecordingMeta, upload: Path) -> Recording:
        """``upload`` is a file inside ``store.incoming``; it is moved, or left for the caller to remove."""
        self._check_meta(meta)
        if len(self.store.list(owner)) >= self.max_recordings:
            raise ServiceError(409, "library_full", "Your library is full. Delete a recording first.")
        ingest.probe(upload, max_duration_s=self.max_duration_s)
        row = self.store.create(owner, meta, upload=upload)
        self.worker.wake()
        return row.recording

    def edit_meta(self, owner: str, rec_id: str, meta: RecordingMeta) -> Recording:
        self._check_meta(meta)
        row = self.store.get(owner, rec_id)
        old = row.recording.meta
        if row.recording.is_demo and not meta.label.startswith(demo.PREFIX):
            meta = meta.model_copy(update={"label": (demo.PREFIX + meta.label)[:120]})
        need = None
        if row.recording.status == RecordingStatus.failed and row.recording.video is None:
            pass  # there is no video to work on
        elif meta.lift != old.lift:
            need = "track"
        elif (meta.outcome, meta.plate_diameter_m) != (old.outcome, old.plate_diameter_m):
            need = "segment"
        row = self.store.edit(owner, rec_id, meta=meta, need=need)
        self.worker.wake()
        return row.recording

    def correct(self, owner: str, rec_id: str, corrections: Corrections) -> Recording:
        row = self.store.get(owner, rec_id)
        self._check_corrections(row, corrections)
        old = row.recording.corrections
        need = None
        if any(
            getattr(old, k) != getattr(corrections, k)
            for k in ("points", "quad", "quad_size_m", "lost_spans")
        ):
            need = "track"
        elif corrections != old or row.recording.status == RecordingStatus.failed:
            need = "segment"  # the store keeps any bigger outstanding work
        if need:
            row = self.store.edit(owner, rec_id, corrections=corrections, need=need)
            self.worker.wake()
        return row.recording

    def delete(self, owner: str, rec_id: str) -> None:
        self.store.delete(owner, rec_id)
        for cache in (self._parts, self._reps, self._comparisons):
            cache.clear()  # deleted means deleted, also in memory

    def delete_owner(self, owner: str) -> None:
        """For the host app: remove everything of a user who disconnects or closes the account."""
        for row in self.store.list(owner):
            self.delete(owner, row.id)

    def file(self, owner: str, rec_id: str, name: str) -> Path:
        row = self.store.get(owner, rec_id)
        path = self.store.path(row, name)
        if not path.is_file():
            if row.recording.status == RecordingStatus.failed:
                raise ServiceError(404, "no_file", "This recording has no playable video because it failed.")
            raise ServiceError(409, "not_ready", "The video is still being prepared.")
        return path

    @staticmethod
    def _check_meta(meta: RecordingMeta) -> None:
        if not meta.label.strip():
            raise ServiceError(422, "invalid", "Give the recording a name.")
        if not _finite(meta.model_dump()):
            raise ServiceError(422, "invalid", "Numbers must be finite.")
        if len(meta.linked_workout_id or "") > MAX_ID:
            raise ServiceError(422, "invalid", "The linked workout id is too long.")
        d = meta.plate_diameter_m
        if d is not None and not 0.1 < d < 0.6:
            raise ServiceError(422, "invalid", "Plate diameter must be between 0.1 and 0.6 m.")
        if meta.recorded_on is not None:
            try:
                date.fromisoformat(meta.recorded_on)
            except ValueError:
                raise ServiceError(422, "invalid", "The date must look like 2026-01-31.") from None

    def _check_corrections(self, row: Row, c: Corrections) -> None:
        def bad(msg: str) -> ServiceError:
            return ServiceError(422, "invalid_corrections", msg)

        v = row.recording.video
        if v is None:
            raise ServiceError(409, "not_ready", "Wait until the video is prepared, then correct it.")
        if not _finite(c.model_dump()):
            raise bad("Numbers must be finite.")
        if len(c.points) > MAX_POINTS or len(c.lost_spans) > MAX_SPANS or len(c.reps or []) > MAX_REPS:
            raise bad(
                f"Too many corrections: at most {MAX_POINTS} points, {MAX_SPANS} spans and {MAX_REPS} reps."
            )

        def inside(x: float, y: float) -> bool:
            return 0 <= x <= v.width and 0 <= y <= v.height

        n = (
            len(ingest.served_pts(self.file(row.owner, row.id, "video.mp4")))
            if c.points or c.lost_spans
            else 0
        )
        for p in c.points:
            if not (0 <= p.i < n and inside(p.x, p.y)):
                raise bad("A corrected point lies outside the video.")
            if p.radius is not None and not 0 < p.radius <= max(v.width, v.height):
                raise bad("The plate radius must be positive and fit in the picture.")
        if any(not 0 <= a <= b < n for a, b in c.lost_spans):
            raise bad("A hidden-bar span must start before it ends and lie inside the video.")
        if c.quad is not None and not all(inside(x, y) for x, y in c.quad):
            raise bad("The marked rectangle must lie inside the picture.")
        if c.quad is not None and not _is_quad(c.quad):
            raise bad("Mark the four corners in order: top left, top right, bottom right, bottom left.")
        if c.quad is not None and (
            c.quad_size_m is None or not 0 < min(c.quad_size_m) <= max(c.quad_size_m) <= 20
        ):
            raise bad("Give the real width and height of the marked rectangle.")
        end = v.duration_s + 0.5
        last = 0.0
        for r in sorted(c.reps or [], key=lambda r: r.start_s):
            if not (0 <= r.start_s < r.end_s <= end):
                raise bad("A rep must start before it ends and lie inside the video.")
            if r.start_s < last - 1e-6:
                raise bad("Two reps overlap. Move their boundaries apart.")
            last = r.end_s
            for span in (r.eccentric, r.pause, r.concentric):
                if span and not (r.start_s - 1e-6 <= span.start_s <= span.end_s <= r.end_s + 1e-6):
                    raise bad("Each phase must lie inside its rep.")
            if r.concentric.end_s <= r.concentric.start_s:
                raise bad("The lifting phase has no length.")

    # ---------- analysis ----------
    def _ready(self, owner: str, rec_id: str) -> Row:
        row = self.store.get(owner, rec_id)
        r = row.recording
        if r.status == RecordingStatus.failed:
            raise ServiceError(409, "failed", r.error or "This recording could not be analysed.")
        if r.status not in DONE or row.analysis_version is None:
            raise ServiceError(409, "processing", f"'{r.meta.label}' is still being analysed.")
        return row

    def _load(self, row: Row, cache: LRU, make: Callable[[Row], object]):
        try:
            return cache.get((row.id, row.analysis_version), lambda: make(row))
        except FileNotFoundError:  # replaced or deleted between the two reads
            self.store.get(row.owner, row.id)
            raise ServiceError(409, "processing", "This recording just changed. Try again.") from None

    def _part(self, row: Row) -> tuple[GhostTrack, MotionSeries, list[GhostRep]]:
        s = self.store
        return self._load(row, self._parts, lambda r: (s.load_track(r), s.load_motion(r), s.load_reps(r)))

    def analysis(self, owner: str, rec_id: str) -> RecordingAnalysis:
        row = self._ready(owner, rec_id)
        track, motion, reps = self._part(row)
        return RecordingAnalysis.model_construct(
            recording=row.recording, track=track, motion=motion, reps=reps
        )

    def suggestions(self, owner: str, rec_id: str, rep: int) -> list[Suggestion]:
        subject = self._ready(owner, rec_id)
        pool: list[Item] = []
        for row in self.store.list(owner):
            if row.recording.status in DONE and row.recording.meta.lift == subject.recording.meta.lift:
                try:
                    pool += [
                        Item(row.recording, r) for r in self._load(row, self._reps, self.store.load_reps)
                    ]
                except ServiceError:
                    continue
        mine = next((p for p in pool if p.rec.id == rec_id and p.rep.index == rep), None)
        if mine is None:
            raise self._no_rep(subject, rep)
        return suggest(mine, pool)

    @staticmethod
    def _no_rep(row: Row, rep: int) -> ServiceError:
        n = row.recording.reps or 0
        return ServiceError(
            404,
            "rep_not_found",
            f"'{row.recording.meta.label}' has {n} rep{'' if n == 1 else 's'}; there is no rep {rep}.",
        )

    def compare(self, owner: str, request: CompareRequest) -> Comparison:
        def bad(code: str, msg: str) -> ServiceError:
            return ServiceError(422, code, msg)

        refs = [request.subject, *request.references]
        keys = [(r.recording_id, r.rep) for r in refs]
        if keys[0] in keys[1:]:
            raise bad("same_rep", "Pick a different rep to compare with: this is the same rep.")
        if len(set(keys)) != len(keys):
            raise bad("duplicate_reference", "The same reference rep was selected twice.")
        rows: dict[str, Row] = {}
        for r in refs:
            if r.recording_id not in rows:
                rows[r.recording_id] = self._ready(owner, r.recording_id)
        lift = rows[request.subject.recording_id].recording.meta.lift
        for row in rows.values():
            if row.recording.meta.lift != lift:
                raise bad("different_lift", f"A {lift} cannot be compared with a {row.recording.meta.lift}.")

        def part(r: RepRef) -> Part:
            row = rows[r.recording_id]
            track, motion, reps = self._part(row)
            rep = next((x for x in reps if x.index == r.rep), None)
            if rep is None:
                raise self._no_rep(row, r.rep)
            return row, track, motion, rep

        def run() -> Comparison:
            subject, references = part(request.subject), [part(r) for r in request.references]
            try:
                result = self.pipeline.compare(subject, references, request)
            except Exception as e:
                if type(e).__name__ != "GhostCompareError":  # sync is imported lazily; its text is for users
                    raise
                raise bad("not_comparable", str(e)) from e
            if any(r.recording.is_demo for r in rows.values()):
                note = "Demo data: synthetic clips rendered for illustration, not a real lifter."
                result = result.model_copy(update={"limits": [note, *result.limits]})
            return result

        versions = tuple((k, r.analysis_version, r.recording.meta.model_dump_json()) for k, r in rows.items())
        return self._comparisons.get((owner, request.model_dump_json(), versions), run)

    # ---------- demo ----------
    def load_demo(self, owner: str) -> list[Recording]:
        have = {r.demo_key: r for r in self.store.list(owner) if r.demo_key}
        if set(have) < set(demo.BY_KEY) and not self.pipeline.demo_available():
            raise ServiceError(503, "demo_unavailable", "Demo clips are not available in this installation.")
        out = []
        for clip in demo.CLIPS:
            row = have.get(clip.key) or self.store.create(owner, clip.meta, demo_key=clip.key)
            if row.recording.status == RecordingStatus.failed:
                row = self.store.edit(
                    owner, row.id, need="render" if row.need in ("render", "ingest") else "segment"
                )
            out.append(row.recording)
        self.worker.wake()
        return out[::-1]
