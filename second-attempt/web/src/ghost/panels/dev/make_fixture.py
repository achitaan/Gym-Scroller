"""Dev only. Synthetic tracks through the REAL motion, segment and compare code -> public/fixture.json.

cd second-attempt/api && python ../web/src/ghost/panels/dev/make_fixture.py
"""
import json
from pathlib import Path

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import CompareRequest, Recording, RecordingAnalysis, RecordingMeta, RepRef
from second_attempt.ghost.motion import build_motion, segment
from second_attempt.ghost.sync import RepSlice, compare
from second_attempt.ghost.synth.trajectories import make_rep, make_track

lib: dict[str, RecordingAnalysis] = {}


def add(rid: str, lift: str, label: str, load: float, rep: dict, **track):
    tr, _ = make_track(make_rep(lift, **rep), **track)
    motion = build_motion(tr)
    reps = segment(tr, motion, Lift(lift))
    lib[rid] = RecordingAnalysis(
        recording=Recording(id=rid, meta=RecordingMeta(lift=lift, label=label, load_kg=load), status="ready", is_demo=True,
                            created_at="2026-01-01T00:00:00Z", reps=len(reps)),
        track=tr, motion=motion, reps=reps)


def piece(rid: str) -> RepSlice:
    a = lib[rid]
    return RepSlice(RepRef(recording_id=rid, rep=a.reps[0].index), a.recording.meta.label, a.recording.meta.lift,
                    a.recording.meta.load_kg, a.track, a.motion, a.reps[0])


add("now", "squat", "Synthetic squat 180 kg, heavy", 180, dict(con_s=2.1, sticking_depth=.65, drift_m=.06, seed=1), seed=1)
add("then", "squat", "Synthetic squat 180 kg, PR", 180, dict(con_s=1.5, sticking_depth=.35, drift_m=.025, seed=2), seed=2)
add("fail", "squat", "Synthetic squat 190 kg, failed", 190, dict(con_s=2.0, fail=True, sticking_depth=.8, drift_m=.07, seed=3), seed=3)
add("gap", "squat", "Synthetic squat 180 kg, occluded", 180, dict(con_s=2.1, sticking_depth=.6, drift_m=.05, seed=4), seed=4,
    occlusions=[(3.3, 3.9)], calibrated=False, pose=False)
add("pull", "deadlift", "Synthetic deadlift 220 kg", 220, dict(con_s=2.2, sticking_depth=.5, seed=5), seed=5)
add("pull2", "deadlift", "Synthetic deadlift 210 kg", 210, dict(con_s=1.7, sticking_depth=.3, seed=6), seed=6)
for i in range(6):
    add(f"b{i}", "squat", f"Synthetic squat 170 kg, set {i + 1}", 170,
        dict(con_s=1.45 + .05 * i, sticking_depth=.3 + .03 * i, drift_m=.02 + .004 * i, seed=20 + i), seed=20 + i)

CASES = {
    "time": ("now", ["then"], "real_time", "vs_pr"),
    "height": ("now", ["then"], "position", "vs_pr"),
    "phase": ("now", ["then"], "phase", "vs_pr"),
    "band": ("now", [f"b{i}" for i in range(6)], "reference_band", "vs_reference"),
    "failed": ("fail", ["then"], "real_time", "success_vs_fail"),
    "failed-height": ("fail", ["then"], "position", "success_vs_fail"),
    "gap-plates": ("gap", ["then"], "real_time", "technique"),
    "deadlift-phase": ("pull", ["pull2"], "phase", "technique"),
}
out = {}
for name, (s, refs, mode, kind) in CASES.items():
    try:
        r = [piece(x) for x in refs]
        c = compare(piece(s), r, CompareRequest(kind=kind, mode=mode, subject=piece(s).ref, references=[x.ref for x in r]))
        out[name] = {"comparison": c.model_dump(mode="json"), "ids": [s, *refs]}
        print(name, c.unit, len(c.grid), c.headline)
    except Exception as e:  # noqa: BLE001
        print(name, "FAILED", type(e).__name__, e)
target = Path(__file__).parent / "public" / "fixture.json"
target.parent.mkdir(exist_ok=True)
lib_json = {k: v.model_dump(mode="json") for k, v in lib.items()}
for v in lib_json.values():
    v["track"]["frames"] = []      # panels never read frames; keeps the file small
target.write_text(json.dumps({"analyses": lib_json, "cases": out}, separators=(",", ":")))
print(target.stat().st_size // 1024, "KB")
