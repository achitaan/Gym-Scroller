"""Real ffmpeg, real sqlite, fake vision: the fake reads the served file's PTS like tracking does."""

from __future__ import annotations

import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from second_attempt.contracts import Calibration, Measure, PhaseSpan, RepOutcome, VideoMeta
from second_attempt.ghost import routes
from second_attempt.ghost.contracts import (
    CameraReport,
    GhostFrame,
    GhostRep,
    GhostTrack,
    MotionSeries,
    PerspectiveReport,
    ReviewSpan,
    Scale,
)
from second_attempt.ghost.service import GhostService, Pipeline, Store, ingest


def ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def make_clip(path, *, seconds=1.5, size="320x240", rate=30, extra=()):
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size={size}:rate={rate}:duration={seconds}",
        "-f",
        "lavfi",
        "-i",
        f"sine=duration={seconds}",
        *extra,
        path,
    )
    return path


def make_rep(index: int, outcome=RepOutcome.completed, needs_review=False) -> GhostRep:
    m = Measure(value=0.5, unit="m", sigma=0.01, confidence=0.9, basis="measured")
    return GhostRep(
        index=index,
        start_s=0,
        end_s=1,
        eccentric=None,
        pause=None,
        concentric=PhaseSpan(start_s=0.2, end_s=0.9),
        order="concentric_first",
        outcome=outcome,
        outcome_confidence=0.9,
        boundary_sigma_s=0.03,
        confidence=0.9,
        needs_review=needs_review,
        rom=m,
        mean_velocity=m,
        peak_velocity=m,
        concentric_duration=m,
        eccentric_duration=m,
        pause_duration=m,
        drift=m,
    )


class FakePipeline(Pipeline):
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.n_reps, self.review, self.drop_frames, self.error = 2, False, 0, None
        self.gate = threading.Event()  # clear it to hold tracking half way
        self.gate.set()
        self.tracking = threading.Event()

    def probe_video(self, path):
        pts = ingest.served_pts(path)
        p = ingest.probe(path, max_duration_s=999)
        return VideoMeta(width=p.width, height=p.height, fps=p.fps, duration_s=pts[-1], analysed_fps=p.fps)

    def track(self, path, lift, corrections, plate_diameter_m, progress):
        self.calls.append("track")
        self.tracking.set()
        progress(0.5)
        while not self.gate.wait(0.05):
            time.sleep(0.25)
            progress(0.5)
        if self.error:
            raise self.error
        pts = ingest.served_pts(path)
        frames = [
            GhostFrame(i=i, t=t, x=10, y=10, cx=10, cy=10, score=1, state="detected")
            for i, t in enumerate(pts[self.drop_frames :])
        ]
        cal = (
            Calibration(
                method="plate_diameter",
                metres_per_pixel=0.002 * plate_diameter_m / 0.45,
                sigma_rel=0.01,
                plate_diameter_m=plate_diameter_m,
            )
            if plate_diameter_m
            else Calibration(method="none", plate_diameter_m=None)
        )
        review = [ReviewSpan(start_i=1, end_i=3, reason="occluded", suggested_i=2)] if self.review else []
        return GhostTrack(
            video=self.probe_video(path),
            calibration=cal,
            frames=frames,
            coverage=1,
            bar_model="fake",
            camera=CameraReport(compensated=False, max_shift_px=0, residual_px=0),
            perspective=PerspectiveReport(corrected=False, method="none"),
            review=review,
        )

    def motion(self, track):
        self.calls.append("motion")
        self.mpp = track.calibration.metres_per_pixel
        n = len(track.frames)
        z = [0.0] * n
        return MotionSeries(
            scale=Scale(unit="px", per_px=1, sigma_rel=0, reason="fake"),
            i=list(range(n)),
            t=[f.t for f in track.frames],
            x=z,
            y=z,
            vx=z,
            vy=z,
            ay=z,
            sigma_pos=z,
            sigma_v=z,
            sigma_a=z,
            observed=[True] * n,
        )

    def segment(self, track, motion, lift, corrections, outcome):
        self.calls.append("segment")
        n = len(corrections.reps) if corrections.reps is not None else self.n_reps
        return [
            make_rep(i + 1, outcome if outcome and i == n - 1 else RepOutcome.completed) for i in range(n)
        ]

    def detector(self):
        return {"name": "fake", "pretrained": False, "note": ""}

    def demo_available(self):
        return True

    def render_demo(self, key, path):
        self.calls.append("render")
        make_clip(path)


@pytest.fixture
def clip(tmp_path):
    return make_clip(tmp_path / "clip.mp4")


@pytest.fixture
def env(tmp_path):
    """client, service, fake pipeline, and ``owner[0]`` as the signed-in user."""
    pipe = FakePipeline()
    service = GhostService(Store(tmp_path / "data"), pipe)
    owner = ["alice"]
    app = routes.create_app()
    app.dependency_overrides[routes.get_service] = lambda: service
    app.dependency_overrides[routes.get_owner] = lambda: owner[0]
    client = TestClient(app)

    def send(path, *, name="x.mp4", consent="true", raw_meta=None, **meta):
        import json

        body = {"lift": "squat", "label": "Set", "load_kg": 100, **meta}
        data = {"meta": raw_meta if raw_meta is not None else json.dumps(body)}
        if consent is not None:
            data["consent"] = consent
        with open(path, "rb") as f:
            return client.post(
                "/api/ghost/recordings",
                files={"file": (name, f, "text/html")},
                data=data,
                headers={"X-CSRF-Token": "abc"},
            )

    def wait(rec_id, timeout=90):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            rec = client.get(f"/api/ghost/recordings/{rec_id}").json()
            if rec["status"] not in ("queued", "processing"):
                return rec
            time.sleep(0.05)
        raise AssertionError(f"still {rec['status']}")

    def add(path, **meta):
        r = send(path, **meta)
        assert r.status_code == 202, r.text
        return wait(r.json()["id"])

    yield SimpleNamespace(
        client=client, service=service, pipe=pipe, owner=owner, send=send, wait=wait, add=add
    )
    pipe.gate.set()
    service.close()
