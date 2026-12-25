"""Regressions from the independent review."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from second_attempt.ghost import routes
from second_attempt.ghost.contracts import RecordingMeta
from second_attempt.ghost.service import GhostService, ServiceError, Store, ingest
from tests.ghost.service.conftest import FakePipeline, ffmpeg, make_clip

API = "/api/ghost"
QUAD = "[[0,0],[9,0],[9,9],[0,9]]"
JSON = {"content-type": "application/json"}


def problem(r, status):
    assert r.status_code == status, r.text
    assert set(r.json()) == {"code", "message"}
    return r.json()["code"]


def sql(service, query, *args):
    con = sqlite3.connect(service.store.db_path)
    with con:
        out = con.execute(query, args).fetchall()
    con.close()
    return out


@pytest.mark.parametrize(
    "body",
    [
        '{"quad": [[NaN,0],[9,0],[9,9],[0,9]], "quad_size_m": [1,1]}',
        f'{{"quad": {QUAD}, "quad_size_m": [Infinity,1]}}',
        f'{{"quad": {QUAD}, "quad_size_m": [1e999,1]}}',
        '{"quad": [[0,0],[9999,0],[9,9],[0,9]], "quad_size_m": [1,1]}',
        '{"points": [{"i":0,"x":NaN,"y":0}]}',
        '{"points": [{"i":0,"x":1,"y":1,"radius":-1e300}]}',
        '{"points": [{"i":0,"x":1,"y":1,"radius":Infinity}]}',
        '{"points": [{"i":999999,"x":1,"y":1}]}',
        '{"points": [' + ",".join(['{"i":0,"x":1,"y":1}'] * 2001) + "]}",
        '{"lost_spans": [' + ",".join(["[0,1]"] * 201) + "]}",
        '{"lost_spans": [[0,999999]]}',
        '{"reps": ['
        + ",".join(['{"start_s":0,"end_s":1,"concentric":{"start_s":0,"end_s":1}}'] * 201)
        + "]}",
    ],
)
def test_bad_corrections_never_reach_the_database(env, clip, body):
    rec = env.add(clip)
    problem(env.client.put(f"{API}/recordings/{rec['id']}/corrections", content=body, headers=JSON), 422)
    assert env.client.get(f"{API}/recordings").json()[0]["status"] == "ready"


def test_unreadable_rows_do_not_break_the_library(env, clip):
    a, b, c = env.add(clip), env.add(clip), env.add(clip)
    broken = '{"quad": null, "quad_size_m": [null, 1]}'
    sql(env.service, "UPDATE recordings SET corrections=?, status='queued' WHERE id=?", broken, a["id"])
    sql(env.service, "UPDATE recordings SET meta='{', status='queued' WHERE id=?", b["id"])
    listed = {r["id"]: r for r in env.client.get(f"{API}/recordings").json()}
    assert set(listed) == {a["id"], c["id"]}
    assert listed[a["id"]]["status"] == "failed" and "Correct" in listed[a["id"]]["error"]
    assert env.client.get(f"{API}/health").status_code == 200
    assert env.add(clip)["status"] == "ready"  # the worker is not stuck on them
    problem(env.client.get(f"{API}/recordings/{b['id']}"), 500)
    assert env.client.delete(f"{API}/recordings/{b['id']}").status_code == 204
    env.client.put(f"{API}/recordings/{a['id']}/corrections", json={})
    assert env.wait(a["id"])["status"] == "ready"


def test_original_is_removed_when_ingest_fails(env, tmp_path):
    make_clip(tmp_path / "short.mp4", seconds=0.2)
    rec = env.add(tmp_path / "short.mp4")
    assert rec["status"] == "failed" and "readable frames" in rec["error"]
    assert list(env.service.store.dir("alice", rec["id"]).iterdir()) == []
    r = env.client.patch(f"{API}/recordings/{rec['id']}", json={"lift": "bench", "label": "x"})
    assert r.json()["status"] == "failed"  # nothing to re-run, and the reason stays


def test_recover_removes_originals_left_by_a_crash(tmp_path):
    service = GhostService(Store(tmp_path), FakePipeline(), start_worker=False)
    dirs = {}
    for need in ("ingest", "track"):
        up = service.store.incoming / need
        up.write_bytes(b"gps")
        row = service.store.create("a", RecordingMeta(lift="squat", label=need), upload=up)
        sql(service, "UPDATE recordings SET need=?, status='processing' WHERE id=?", need, row.id)
        dirs[need] = service.store.dir("a", row.id)
    (dirs["ingest"] / "encoding.tmp.mp4").write_bytes(b"x")
    service.store.recover()
    assert [f.name for f in dirs["ingest"].iterdir()] == ["upload.bin"]
    assert list(dirs["track"].iterdir()) == []


def test_truncated_video_is_refused(tmp_path):
    make_clip(tmp_path / "a.mp4", seconds=2, extra=("-an", "-g", "5", "-movflags", "+faststart"))
    data = (tmp_path / "a.mp4").read_bytes()
    (tmp_path / "cut.mp4").write_bytes(data[: len(data) // 2])
    with pytest.raises(ServiceError) as e:
        ingest.normalise(tmp_path / "cut.mp4", tmp_path / "out.mp4", max_duration_s=10)
    assert e.value.code == "incomplete" and "2.0 s" in e.value.message
    # longer sound than picture is not damage
    ffmpeg(
        "-i", tmp_path / "a.mp4", "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "copy", tmp_path / "snd.mp4"
    )
    assert len(ingest.normalise(tmp_path / "snd.mp4", tmp_path / "out.mp4", max_duration_s=10)) == 60


def test_absurd_pixel_aspect_is_refused(tmp_path):
    make_clip(tmp_path / "a.mp4", extra=("-vf", "setsar=4000/1"))
    with pytest.raises(ServiceError) as e:
        ingest.probe(tmp_path / "a.mp4", max_duration_s=10)
    assert e.value.code == "bad_dimensions"


def test_every_error_is_an_api_error(env, clip):
    rec = env.add(clip)
    url = f"{API}/recordings/{rec['id']}"
    c = TestClient(env.client.app, raise_server_exceptions=False)
    problem(c.patch(url, content=b'{"label": "\xff"}', headers=JSON), 400)
    problem(c.put(url + "/corrections", content=b"[" * 200_000, headers=JSON), 400)
    problem(c.patch(url, json={"lift": "squat", "label": "x", "linked_workout_id": "y" * 500}), 422)
    big = {"lift": "squat", "label": "x", "linked_workout_id": "y" * 2_000_000}
    assert problem(c.patch(url, json=big), 413) == "too_large"
    assert problem(c.get("/nowhere"), 404) == "not_found"
    assert problem(c.put(url), 405) == "method_not_allowed"
    for value in ("bytes=abc", "bytes=5-2", "bytes=99999999-"):
        r = c.get(url + "/video", headers={"Range": value})
        assert problem(r, r.status_code) == "bad_range" and r.status_code in (400, 416)
    env.pipe.compare = lambda *a: 1 / 0
    ref = {"recording_id": rec["id"], "rep": 1}
    body = {"kind": "vs_pr", "mode": "position", "subject": ref, "references": [{**ref, "rep": 2}]}
    r = c.post(f"{API}/compare", json=body)
    assert problem(r, 500) == "internal" and "division" not in r.text


def test_host_sign_in_errors_keep_status_and_headers(env):
    def signed_out():
        raise HTTPException(401, "Sign in first.", headers={"WWW-Authenticate": "Cookie"})

    host = FastAPI()
    host.include_router(routes.router)
    host.dependency_overrides[routes.get_service] = lambda: env.service
    host.dependency_overrides[routes.get_owner] = signed_out
    r = TestClient(host).get(f"{API}/recordings")
    assert problem(r, 401) == "unauthorized" and r.headers["www-authenticate"] == "Cookie"
