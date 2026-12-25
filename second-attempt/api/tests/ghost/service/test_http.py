from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from second_attempt.ghost import routes
from second_attempt.ghost.service import GhostService, Store
from tests.ghost.service.conftest import FakePipeline

API = "/api/ghost"


def code(r, status):
    assert r.status_code == status, r.text
    assert set(r.json()) == {"code", "message"}
    return r.json()["code"]


def test_upload_to_analysis(env, clip):
    rec = env.add(clip, label="Top set")
    assert rec["status"] == "ready" and rec["progress"] == 1 and rec["reps"] == 2 and not rec["is_demo"]
    a = env.client.get(f"{API}/recordings/{rec['id']}/analysis").json()
    assert (
        len(a["track"]["frames"]) == 45 and a["reps"][1]["index"] == 2 and a["recording"]["id"] == rec["id"]
    )
    assert env.client.get(f"{API}/recordings/{rec['id']}/poster").content[:2] == b"\xff\xd8"
    assert [r["id"] for r in env.client.get(f"{API}/recordings").json()] == [rec["id"]]
    d = env.service.store.dir("alice", rec["id"])
    assert sorted(p.name.split(".")[0] for p in d.iterdir()) == ["motion", "poster", "reps", "track", "video"]
    assert not list(env.service.store.incoming.iterdir())


@pytest.mark.parametrize("consent", [None, "false", "", "True"])
def test_upload_needs_consent(env, clip, consent):
    assert code(env.send(clip, consent=consent), 422) == "consent_required"
    assert not list(env.service.store.incoming.iterdir()) and not list(env.service.store.files.glob("*/*"))


def test_other_owner_gets_404_everywhere(env, clip):
    rec = env.add(clip)
    env.owner[0] = "mallory"
    c, url = env.client, f"{API}/recordings/{rec['id']}"
    meta = {"lift": "squat", "label": "stolen"}
    assert c.get(f"{API}/recordings").json() == []
    ref = {"recording_id": rec["id"], "rep": 1}
    body = {"kind": "vs_pr", "mode": "position", "subject": ref, "references": [{**ref, "rep": 2}]}
    for r in (
        c.get(url),
        c.get(url + "/video"),
        c.get(url + "/poster"),
        c.get(url + "/analysis"),
        c.delete(url),
        c.patch(url, json=meta),
        c.put(url + "/corrections", json={}),
        c.post(f"{API}/compare", json=body),
        c.get(f"{API}/suggestions", params={"subject": rec["id"], "rep": 1}),
    ):
        assert code(r, 404) == "not_found"
    env.owner[0] = "alice"
    assert c.get(url).json()["meta"]["label"] == "Set"


@pytest.mark.parametrize("bad", ["..", "%2e%2e%2fghost.db", "0" * 23, "0" * 24 + "%0a", "A" * 24, "x'--"])
def test_hostile_ids(env, bad):
    assert env.client.get(f"{API}/recordings/{bad}/analysis").status_code == 404


def test_range_requests(env, clip):
    rec = env.add(clip)
    url = f"{API}/recordings/{rec['id']}/video"
    full = env.client.get(url)
    n = len(full.content)
    assert full.status_code == 200 and full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-type"] == "video/mp4" and "private" in full.headers["cache-control"]

    def get(rng):
        return env.client.get(url, headers={"Range": rng})

    r = get("bytes=10-19")
    assert (r.status_code, r.content) == (206, full.content[10:20])
    assert r.headers["content-range"] == f"bytes 10-19/{n}"
    assert get("bytes=-7").content == full.content[-7:]
    assert get(f"bytes={n - 5}-").content == full.content[-5:]
    assert get("bytes=0-999999999").headers["content-range"] == f"bytes 0-{n - 1}/{n}"
    r = get(f"bytes={n}-")
    assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{n}"
    assert env.client.head(url).headers["content-length"] == str(n)


def test_delete_is_real(env, clip):
    rec = env.add(clip, label="secret-label")
    d = env.service.store.dir("alice", rec["id"])
    assert d.exists()
    assert env.client.delete(f"{API}/recordings/{rec['id']}").status_code == 204
    assert not d.exists()
    assert code(env.client.get(f"{API}/recordings/{rec['id']}/video"), 404) == "not_found"
    for f in env.service.store.root.glob("ghost.db*"):
        assert b"secret-label" not in f.read_bytes()


def test_delete_while_tracking_cancels(env, clip):
    env.pipe.gate.clear()
    rec = env.send(clip).json()
    assert env.pipe.tracking.wait(10)
    assert code(env.client.get(f"{API}/recordings/{rec['id']}/analysis"), 409) == "processing"
    d = env.service.store.dir("alice", rec["id"])
    env.client.delete(f"{API}/recordings/{rec['id']}")
    deadline = time.monotonic() + 5
    while env.service.store.claim() is None and (d.exists() or time.monotonic() < deadline - 4):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert not d.exists() and "motion" not in env.pipe.calls


def test_corrections_rerun_only_what_changed(env, clip):
    rec = env.add(clip)
    url = f"{API}/recordings/{rec['id']}/corrections"
    env.pipe.calls.clear()

    def put(**c):
        env.pipe.calls.clear()
        r = env.client.put(url, json=c)
        assert r.status_code == 202, r.text
        return env.wait(rec["id"])

    rep = {"start_s": 0, "end_s": 1, "concentric": {"start_s": 0.2, "end_s": 0.9}}
    assert put(reps=[rep])["reps"] == 1 and env.pipe.calls == ["motion", "segment"]
    put(reps=[rep], plate_diameter_m=0.3)
    assert env.pipe.calls == ["motion", "segment"] and env.pipe.mpp == pytest.approx(0.002 * 0.3 / 0.45)
    put(reps=[rep], plate_diameter_m=0.3)
    assert env.pipe.calls == []  # nothing changed, nothing to redo
    env.pipe.calls.clear()
    env.client.patch(
        f"{API}/recordings/{rec['id']}", json={"lift": "squat", "label": "x", "plate_diameter_m": None}
    )
    env.wait(rec["id"])
    assert env.pipe.calls == ["motion", "segment"]  # 0.3 m from the corrections still applies
    put()
    assert env.pipe.calls == ["motion", "segment"] and env.pipe.mpp is None
    env.client.patch(
        f"{API}/recordings/{rec['id']}", json={"lift": "squat", "label": "x", "plate_diameter_m": 0.45}
    )
    env.wait(rec["id"])
    out = put(points=[{"i": 3, "x": 5, "y": 5}])
    assert env.pipe.calls == ["track", "motion", "segment"] and out["reps"] == 2
    assert env.pipe.mpp == pytest.approx(0.002)
    assert out["corrections"]["points"][0]["i"] == 3
    assert len(list(env.service.store.dir("alice", rec["id"]).glob("*.gz"))) == 3


def test_newer_corrections_win_over_running_job(env, clip):
    rec = env.add(clip)
    url = f"{API}/recordings/{rec['id']}/corrections"
    env.pipe.tracking.clear()
    env.pipe.gate.clear()
    env.client.put(url, json={"points": [{"i": 1, "x": 1, "y": 1}]})
    assert env.pipe.tracking.wait(10)
    rep = {"start_s": 0, "end_s": 1, "concentric": {"start_s": 0.2, "end_s": 0.9}}
    env.client.put(url, json={"points": [{"i": 1, "x": 1, "y": 1}], "reps": [rep]})
    env.pipe.gate.set()
    out = env.wait(rec["id"])
    # the second request alone needs no tracking, but the first one's tracking never finished
    assert out["reps"] == 1 and env.pipe.calls.count("track") == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"points": [{"i": 0, "x": 99999, "y": 0}]},
        {"lost_spans": [[5, 2]]},
        {"quad": [[0, 0], [1, 0], [1, 1], [0, 1]]},
        {"quad": [[1, 1], [20, 20], [40, 40], [60, 60]], "quad_size_m": [1, 1]},  # on one line
        {"quad": [[1, 1], [60, 60], [60, 1], [1, 60]], "quad_size_m": [1, 1]},  # crossed
        {"plate_diameter_m": 3},
        {"reps": [{"start_s": 0, "end_s": 1, "concentric": {"start_s": 0.5, "end_s": 1.4}}]},
        {
            "reps": [
                {"start_s": 0, "end_s": 1, "concentric": {"start_s": 0, "end_s": 1}},
                {"start_s": 0.5, "end_s": 1.2, "concentric": {"start_s": 0.6, "end_s": 1.2}},
            ]
        },
    ],
)
def test_bad_corrections(env, clip, bad):
    rec = env.add(clip)
    code(env.client.put(f"{API}/recordings/{rec['id']}/corrections", json=bad), 422)
    assert env.client.get(f"{API}/recordings/{rec['id']}").json()["status"] == "ready"


def test_needs_review_and_failures(env, clip):
    env.pipe.review = True
    assert env.add(clip)["status"] == "needs_review"
    env.pipe.review, env.pipe.n_reps = False, 0
    assert env.add(clip)["status"] == "needs_review"
    env.pipe.n_reps, env.pipe.error = 1, RuntimeError("/secret/path exploded")
    rec = env.add(clip)
    assert rec["status"] == "failed" and "/secret" not in rec["error"]
    assert code(env.client.get(f"{API}/recordings/{rec['id']}/analysis"), 409) == "failed"
    env.pipe.error = None  # sending the corrections again retries
    env.client.put(f"{API}/recordings/{rec['id']}/corrections", json={})
    assert env.wait(rec["id"])["status"] == "ready"


def test_frame_mismatch_is_not_saved(env, clip):
    env.pipe.drop_frames = 1
    rec = env.add(clip)
    assert rec["status"] == "failed" and "do not line up" in rec["error"]


def test_patch_meta(env, clip):
    rec = env.add(clip)
    url = f"{API}/recordings/{rec['id']}"
    env.pipe.calls.clear()
    assert env.client.patch(url, json={"lift": "squat", "label": "New"}).json()["meta"]["label"] == "New"
    assert env.wait(rec["id"])["status"] == "ready" and env.pipe.calls == []
    env.client.patch(url, json={"lift": "squat", "label": "New", "outcome": "failed"})
    env.wait(rec["id"])
    assert env.pipe.calls == ["motion", "segment"]
    env.client.patch(url, json={"lift": "bench", "label": "New"})
    env.wait(rec["id"])
    assert env.pipe.calls.count("track") == 1
    code(env.client.patch(url, json={"lift": "bench", "label": "New", "recorded_on": "yesterday"}), 422)


def test_restart_resumes_and_other_process_waits(tmp_path, clip, env):
    env.pipe.gate.clear()
    rec = env.send(clip).json()
    assert env.pipe.tracking.wait(10)
    other = FakePipeline()
    second = GhostService(Store(env.service.store.root), other)
    try:
        time.sleep(0.3)
        assert other.calls == []  # the lock holder is alive
        env.service.close()  # stops mid job, like a redeploy
        assert env.wait(rec["id"])["status"] == "ready"
        assert other.calls == ["track", "motion", "segment"]
    finally:
        second.close()


def test_upload_limits_and_malformed(env, clip):
    env.service.max_upload_bytes = 1000
    assert code(env.send(clip), 413) == "too_large"
    env.service.max_upload_bytes = 1 << 30
    assert code(env.send(clip, raw_meta="{nope"), 422) == "invalid"
    assert code(env.send(clip, raw_meta='{"lift":"curl","label":"x"}'), 422) == "invalid"
    assert code(env.client.post(f"{API}/recordings", json={}), 415) == "invalid"
    r = env.client.post(
        f"{API}/recordings", content=b"junk", headers={"content-type": "multipart/form-data; boundary=x"}
    )
    code(r, 422)
    assert (
        code(
            env.client.post(
                f"{API}/recordings", data={"consent": "true", "meta": "{}"}, files={"other": b"x"}
            ),
            422,
        )
        == "invalid"
    )
    env.service.max_recordings = 1
    env.add(clip)
    assert code(env.send(clip), 409) == "library_full"
    assert not list(env.service.store.incoming.iterdir())


def test_other_sites_cannot_write(env):
    for origin, status in (
        ("https://evil.example", 403),
        ("http://localhost.evil.example", 403),
        ("http://localhost:5173", 200),
        ("http://testserver", 200),
    ):
        assert env.client.post(f"{API}/demo", headers={"Origin": origin}).status_code == status, origin
    assert env.client.get(f"{API}/recordings", headers={"Host": "evil.example"}).status_code == 400
    r = env.client.get(f"{API}/recordings", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_demo_is_labelled_and_idempotent(env):
    first = env.client.post(f"{API}/demo").json()
    again = env.client.post(f"{API}/demo").json()
    assert [r["id"] for r in first] == [r["id"] for r in again] and len(first) == 5
    assert all(r["is_demo"] and r["meta"]["label"].startswith("Demo · ") for r in first)
    for r in first:
        assert env.wait(r["id"])["status"] == "ready"
    assert env.client.get(f"{API}/health").json()["demo_loaded"] is True
    url = f"{API}/recordings/{first[0]['id']}"
    assert (
        env.client.patch(url, json={"lift": "squat", "label": "Mine"}).json()["meta"]["label"]
        == "Demo · Mine"
    )
    env.client.delete(url)
    assert len(env.client.post(f"{API}/demo").json()) == 5
    env.owner[0] = "bob"
    assert env.client.get(f"{API}/recordings").json() == []


def test_compare_lookup_errors_and_cache(env, clip):
    class GhostCompareError(ValueError):
        pass

    a, b, bench = env.add(clip), env.add(clip), env.add(clip, lift="bench")
    calls = []

    def fake(subject, refs, request):
        calls.append(1)
        raise GhostCompareError("These reps cannot be aligned.")

    env.pipe.compare = fake

    def post(s, *rs):
        refs = [{"recording_id": i, "rep": n} for i, n in (s, *rs)]
        return env.client.post(
            f"{API}/compare",
            json={"kind": "same_load", "mode": "position", "subject": refs[0], "references": refs[1:]},
        )

    x, y = (a["id"], 1), (b["id"], 1)
    assert code(post(x, x), 422) == "same_rep"
    assert code(post(x, y, y), 422) == "duplicate_reference"
    assert code(post(x, (bench["id"], 1)), 422) == "different_lift"
    assert code(post(x, (b["id"], 9)), 404) == "rep_not_found"
    assert code(post(x, ("0" * 24, 1)), 404) == "not_found"
    assert code(post(x), 422) == "invalid"
    assert calls == []
    r = post(x, y)
    assert code(r, 422) == "not_comparable" and "aligned" in r.json()["message"]


def test_router_mounts_in_a_host_app(env, clip):
    host = FastAPI()
    host.include_router(routes.router)
    host.dependency_overrides[routes.get_service] = lambda: env.service
    c = TestClient(host)
    assert code(c.get(f"{API}/recordings/nope"), 404) == "not_found"
    assert code(c.get(f"{API}/suggestions"), 422) == "invalid"


def test_concurrent_demo_requests_make_one_set(tmp_path):
    service = GhostService(Store(tmp_path), FakePipeline(), start_worker=False)
    ts = [threading.Thread(target=service.load_demo, args=("a",)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(service.list("a")) == 5
    assert len(list(service.store.files.glob("*/*"))) == 5


def test_unknown_schema_version_is_refused(tmp_path):
    Store(tmp_path)
    con = sqlite3.connect(tmp_path / "ghost.db")
    con.execute("PRAGMA user_version=99")
    con.close()
    with pytest.raises(RuntimeError, match="schema version"):
        Store(tmp_path)
