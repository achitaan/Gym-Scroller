"""sqlite rows plus files on disk. Every public lookup is scoped by owner.

Analysis files carry the version of the job that wrote them. The row names the current version, so
readers never see a track from one run and reps from another.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import os
import re
import secrets
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from second_attempt.contracts import VideoMeta
from second_attempt.ghost.contracts import (
    Corrections,
    GhostRep,
    GhostTrack,
    MotionSeries,
    Recording,
    RecordingMeta,
    RecordingStatus,
)
from second_attempt.ghost.service.errors import Cancelled, ServiceError, not_found

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
STAGES = ("segment", "track", "ingest", "render")  # later entries redo everything before them
STALE_FILE_S = 3600
_ID = re.compile(r"[0-9a-f]{24}\Z")
_REPS = TypeAdapter(list[GhostRep])

_SCHEMA = """
CREATE TABLE recordings (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  meta TEXT NOT NULL,
  corrections TEXT NOT NULL,
  status TEXT NOT NULL,
  progress REAL NOT NULL DEFAULT 0,
  error TEXT,
  demo_key TEXT,
  created_at TEXT NOT NULL,
  queued_at REAL NOT NULL,
  video TEXT,
  reps INTEGER,
  need TEXT,                       -- work still to do, one of STAGES, NULL when up to date
  version INTEGER NOT NULL DEFAULT 1,     -- bumped whenever running work becomes obsolete
  analysis_version INTEGER         -- version whose analysis files are current
);
CREATE INDEX recordings_owner ON recordings(owner, created_at);
CREATE INDEX recordings_queue ON recordings(status, queued_at);
CREATE UNIQUE INDEX recordings_demo ON recordings(owner, demo_key) WHERE demo_key IS NOT NULL;
"""


@dataclass(frozen=True)
class Row:
    owner: str
    recording: Recording
    need: str | None
    version: int
    analysis_version: int | None
    demo_key: str | None

    @property
    def id(self) -> str:
        return self.recording.id


def default_root() -> Path:
    env = os.environ.get("GHOST_DATA_DIR")
    return Path(env).expanduser() if env else Path.home() / ".local/share/second-attempt/ghost"


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Store:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root or default_root()).expanduser().resolve()
        self.files = self.root / "files"
        self.incoming = self.root / "incoming"
        for d in (self.root, self.files, self.incoming):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path = self.root / "ghost.db"
        self._migrate()

    # ---------- sqlite ----------
    @contextmanager
    def _db(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA secure_delete=ON")
        try:
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def _migrate(self) -> None:
        con = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        try:
            con.execute("PRAGMA journal_mode=WAL")
        finally:
            con.close()
        os.chmod(self.db_path, 0o600)
        with self._db(write=True) as con:
            have = con.execute("PRAGMA user_version").fetchone()[0]
            if have == 0:
                for stmt in _SCHEMA.split(";\n"):
                    if stmt.strip():
                        con.execute(stmt)
                con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif have != SCHEMA_VERSION:
                raise RuntimeError(f"{self.db_path} has schema version {have}, expected {SCHEMA_VERSION}")

    @staticmethod
    def _row(r: sqlite3.Row) -> Row:
        status, error = r["status"], r["error"]
        try:
            corrections = Corrections.model_validate_json(r["corrections"])
        except ValidationError:  # still list it, so the user can correct or delete it
            log.error("recording %s has unreadable corrections", r["id"])
            corrections, status = Corrections(), "failed"
            error = "The saved corrections could not be read. Correct the clip again."
        return Row(
            owner=r["owner"],
            recording=Recording(
                id=r["id"],
                meta=RecordingMeta.model_validate_json(r["meta"]),
                status=RecordingStatus(status),
                progress=r["progress"],
                error=error,
                is_demo=r["demo_key"] is not None,
                created_at=datetime.fromisoformat(r["created_at"]),
                video=VideoMeta.model_validate_json(r["video"]) if r["video"] else None,
                reps=r["reps"],
                corrections=corrections,
            ),
            need=r["need"],
            version=r["version"],
            analysis_version=r["analysis_version"],
            demo_key=r["demo_key"],
        )

    # ---------- paths ----------
    def dir(self, owner: str, rec_id: str) -> Path:
        if not _ID.match(rec_id):
            raise not_found()
        # The owner string comes from the host application: hash it, never use it as a path.
        return self.files / hashlib.sha256(owner.encode()).hexdigest()[:32] / rec_id

    def path(self, row: Row, name: str) -> Path:
        return self.dir(row.owner, row.id) / name

    # ---------- queries ----------
    def get(self, owner: str, rec_id: str) -> Row:
        if not _ID.match(rec_id):
            raise not_found()
        with self._db() as con:
            r = con.execute("SELECT * FROM recordings WHERE id=? AND owner=?", (rec_id, owner)).fetchone()
        if r is None:
            raise not_found()
        return self._row(r)

    def list(self, owner: str) -> list[Row]:
        with self._db() as con:
            rs = con.execute(
                "SELECT * FROM recordings WHERE owner=? ORDER BY created_at DESC, rowid DESC", (owner,)
            ).fetchall()
        out = []
        for r in rs:
            try:
                out.append(self._row(r))
            except ValueError:  # one damaged row must not hide all the others
                log.exception("recording %s is unreadable", r["id"])
        return out

    def version(self, owner: str, rec_id: str) -> int | None:
        with self._db() as con:
            r = con.execute(
                "SELECT version FROM recordings WHERE id=? AND owner=?", (rec_id, owner)
            ).fetchone()
        return r["version"] if r else None

    # ---------- changes ----------
    def create(
        self, owner: str, meta: RecordingMeta, *, upload: Path | None = None, demo_key: str | None = None
    ) -> Row:
        rec_id = secrets.token_hex(12)
        d = self.dir(owner, rec_id)
        d.mkdir(parents=True, mode=0o700)
        try:
            if upload is not None:
                upload.replace(d / "upload.bin")
            with self._db(write=True) as con:
                con.execute(
                    "INSERT INTO recordings(id,owner,meta,corrections,status,demo_key,created_at,"
                    "queued_at,need) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        rec_id,
                        owner,
                        meta.model_dump_json(),
                        Corrections().model_dump_json(),
                        "queued",
                        demo_key,
                        datetime.now(UTC).isoformat(),
                        time.time(),
                        "ingest" if upload else "render",
                    ),
                )
        except sqlite3.IntegrityError:
            shutil.rmtree(d, ignore_errors=True)  # a concurrent request made this demo first
            existing = next((r for r in self.list(owner) if demo_key and r.demo_key == demo_key), None)
            if existing is None:
                raise
            return existing
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return self.get(owner, rec_id)

    def edit(
        self,
        owner: str,
        rec_id: str,
        *,
        meta: RecordingMeta | None = None,
        corrections: Corrections | None = None,
        need: str | None = None,
    ) -> Row:
        """Change inputs. ``need`` queues work; it never downgrades work that is still outstanding."""
        with self._db(write=True) as con:
            r = con.execute("SELECT * FROM recordings WHERE id=? AND owner=?", (rec_id, owner)).fetchone()
            if r is None:
                raise not_found()
            if meta is not None:
                con.execute("UPDATE recordings SET meta=? WHERE id=?", (meta.model_dump_json(), rec_id))
            if corrections is not None:
                con.execute(
                    "UPDATE recordings SET corrections=? WHERE id=?", (corrections.model_dump_json(), rec_id)
                )
            if need is not None:
                need = max(need, r["need"] or "segment", key=STAGES.index)
                con.execute(
                    "UPDATE recordings SET need=?, status='queued', progress=0, error=NULL, queued_at=?,"
                    " version=version+1 WHERE id=?",
                    (need, time.time(), rec_id),
                )
        return self.get(owner, rec_id)

    def delete(self, owner: str, rec_id: str) -> None:
        d = self.dir(owner, rec_id)
        with self._db(write=True) as con:
            if con.execute("DELETE FROM recordings WHERE id=? AND owner=?", (rec_id, owner)).rowcount == 0:
                raise not_found()
        self.remove_files(d)
        con = sqlite3.connect(self.db_path, timeout=5)
        try:  # do not leave the old row behind in the WAL file
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError:
            pass
        finally:
            con.close()

    @staticmethod
    def remove_files(d: Path) -> None:
        for _ in range(5):  # a job may be writing into it right now
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                return
            time.sleep(0.05)

    @staticmethod
    def drop_originals(d: Path) -> None:
        """The original may hold GPS and audio. Only the normalised copy is ever kept."""
        for name in ("upload.bin", "render.mp4"):
            (d / name).unlink(missing_ok=True)

    # ---------- worker side ----------
    def recover(self) -> None:
        """Called once by the process that owns the worker: requeue interrupted work, sweep orphans."""
        with self._db(write=True) as con:
            con.execute("UPDATE recordings SET status='queued', progress=0 WHERE status='processing'")
            known = {r["id"] for r in con.execute("SELECT id FROM recordings")}
            past_upload = {
                r["id"]
                for r in con.execute(
                    "SELECT id FROM recordings WHERE status='failed' OR need IS NULL"
                    " OR need NOT IN ('render','ingest')"
                )
            }
        for d in self.files.glob("*/*"):
            for f in (*d.glob("*.tmp.*"), *d.glob(".*.tmp")):
                f.unlink(missing_ok=True)
            if d.name in past_upload:  # stopped between two steps: the original must go
                self.drop_originals(d)
        cutoff = time.time() - STALE_FILE_S
        for d in self.files.glob("*/*"):
            if d.name not in known and d.stat().st_mtime < cutoff:
                self.remove_files(d)
        for f in self.incoming.iterdir():
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)

    def claim(self) -> Row | None:
        while True:
            with self._db(write=True) as con:
                r = con.execute(
                    "UPDATE recordings SET status='processing', progress=0 WHERE id="
                    "(SELECT id FROM recordings WHERE status='queued' ORDER BY queued_at LIMIT 1) RETURNING *"
                ).fetchone()
            if r is None:
                return None
            try:
                row = self._row(r)
            except ValueError:
                row = None
            if row is not None and row.recording.status != RecordingStatus.failed:
                return row
            message = row.recording.error if row else "This recording could not be read."
            with self._db(write=True) as con:
                con.execute("UPDATE recordings SET status='failed', error=? WHERE id=?", (message, r["id"]))

    def progress(self, row: Row, value: float) -> None:
        """Record progress; raises Cancelled when the row is gone or newer work superseded this job."""
        with self._db(write=True) as con:
            n = con.execute(
                "UPDATE recordings SET progress=max(progress, ?) WHERE id=? AND version=?",
                (min(max(value, 0.0), 1.0), row.id, row.version),
            ).rowcount
        if n == 0:
            raise Cancelled

    def advance(self, row: Row, need: str, video: VideoMeta | None = None) -> None:
        """A stage finished. Its file product does not depend on corrections, so it survives them."""
        with self._db(write=True) as con:
            n = con.execute(
                "UPDATE recordings SET need=?, video=coalesce(?, video) WHERE id=?",
                (need, video.model_dump_json() if video else None, row.id),
            ).rowcount
        if n == 0:
            raise Cancelled

    def finish(self, row: Row, track: GhostTrack, motion: MotionSeries, reps: list[GhostRep]) -> None:
        d, v = self.dir(row.owner, row.id), row.version
        blobs = {
            f"track.{v}.json.gz": track.model_dump_json().encode(),
            f"motion.{v}.json.gz": motion.model_dump_json().encode(),
            f"reps.{v}.json.gz": _REPS.dump_json(reps),
        }
        review = bool(track.review) or any(r.needs_review for r in reps) or not reps
        status = RecordingStatus.needs_review if review else RecordingStatus.ready
        try:
            for name, data in blobs.items():
                write_atomic(d / name, gzip.compress(data, 5, mtime=0))
        except FileNotFoundError:
            raise Cancelled from None  # deleted meanwhile
        with self._db(write=True) as con:
            n = con.execute(
                "UPDATE recordings SET status=?, progress=1, error=NULL, need=NULL, reps=?, video=?,"
                " analysis_version=? WHERE id=? AND version=?",
                (status, len(reps), track.video.model_dump_json(), v, row.id, v),
            ).rowcount
        keep = v if n else row.analysis_version
        for f in d.glob("*.json.gz"):
            if keep is None or f.name.split(".")[1] != str(keep):
                f.unlink(missing_ok=True)
        if n == 0:
            raise Cancelled

    def fail(self, row: Row, message: str) -> bool:
        """False when newer work has replaced this job, which then must not be reported as failed."""
        with self._db(write=True) as con:
            n = con.execute(
                "UPDATE recordings SET status='failed', error=? WHERE id=? AND version=?",
                (message, row.id, row.version),
            ).rowcount
        return n > 0

    # ---------- analysis files ----------
    def _read(self, row: Row, kind: str) -> bytes:
        if row.analysis_version is None:
            raise ServiceError(409, "not_ready", "This recording has not been analysed yet.")
        return gzip.decompress(self.path(row, f"{kind}.{row.analysis_version}.json.gz").read_bytes())

    def load_track(self, row: Row) -> GhostTrack:
        return GhostTrack.model_validate_json(self._read(row, "track"))

    def load_motion(self, row: Row) -> MotionSeries:
        return MotionSeries.model_validate_json(self._read(row, "motion"))

    def load_reps(self, row: Row) -> list[GhostRep]:
        return _REPS.validate_json(self._read(row, "reps"))
