"""One rendered clip through the real modules: upload, tracking, segmentation, suggestions, comparison."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from second_attempt.ghost import routes
from second_attempt.ghost.contracts import Comparison, RecordingAnalysis
from second_attempt.ghost.service import GhostService, Store, ingest

API = "/api/ghost"


def test_real_pipeline(tmp_path):
    try:
        from second_attempt.ghost.motion import segment  # noqa: F401
        from second_attempt.ghost.sync import compare  # noqa: F401
        from second_attempt.ghost.synth.render import render_video
        from second_attempt.ghost.synth.trajectories import make_rep
        from second_attempt.ghost.vision import track_video  # noqa: F401
    except ImportError as e:
        pytest.skip(f"not everything is installed: {e}")
    reps = [
        make_rep("squat", ecc_s=0.8, con_s=1.0, pause_s=0.2, sticking_depth=d, seed=i)
        for i, d in enumerate((0.1, 0.5))
    ]
    truth = render_video(reps, tmp_path / "clip.mp4", size=(360, 640), seed=1)
    service = GhostService(Store(tmp_path / "data"))
    app = routes.create_app()
    app.dependency_overrides[routes.get_service] = lambda: service
    c = TestClient(app)
    try:
        with open(tmp_path / "clip.mp4", "rb") as f:
            meta = {"lift": "squat", "label": "Set", "load_kg": 100}
            rec = c.post(
                f"{API}/recordings", files={"file": f}, data={"consent": "true", "meta": json.dumps(meta)}
            )
        assert rec.status_code == 202, rec.text
        url = f"{API}/recordings/{rec.json()['id']}"
        end = time.monotonic() + 240
        while (now := c.get(url).json())["status"] in ("queued", "processing") and time.monotonic() < end:
            time.sleep(0.3)
        assert now["status"] in ("ready", "needs_review"), now
        a = RecordingAnalysis.model_validate(c.get(url + "/analysis").json())
        (tmp_path / "served.mp4").write_bytes(c.get(url + "/video").content)
        assert [x.t for x in a.track.frames] == pytest.approx(
            ingest.served_pts(tmp_path / "served.mp4"), abs=1e-3
        )
        assert len(a.track.frames) == truth.t.size and len(a.reps) == 2
        assert a.motion.scale.unit == "m"
        for rep, want in zip(a.reps, truth.reps, strict=True):
            assert rep.rom.value == pytest.approx(want.rom_m, rel=0.08)
            assert rep.concentric.start_s == pytest.approx(want.concentric.start_s, abs=0.15)
        s = c.get(f"{API}/suggestions", params={"subject": now["id"], "rep": 1}).json()
        assert [x["kind"] for x in s] == ["first_vs_last"]
        for mode in ("real_time", "position", "phase"):
            r = c.post(f"{API}/compare", json={**s[0]["request"], "mode": mode})
            assert r.status_code == 200, r.text
            Comparison.model_validate(r.json())
    finally:
        service.close()
