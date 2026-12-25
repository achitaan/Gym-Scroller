from __future__ import annotations

from datetime import UTC, datetime

from second_attempt.contracts import RepOutcome
from second_attempt.ghost.contracts import Recording, RecordingMeta
from second_attempt.ghost.service.suggest import Item, suggest
from tests.ghost.service.conftest import make_rep

F = RepOutcome.failed


def rec(id, load, *outcomes, demo=False, **meta):
    m = RecordingMeta(**{"lift": "squat", "label": id, "load_kg": load, **meta})
    r = Recording(id=id, meta=m, status="ready", created_at=datetime(2026, 1, 1, tzinfo=UTC), is_demo=demo)
    return [Item(r, make_rep(i + 1, o)) for i, o in enumerate(outcomes or [RepOutcome.completed])]


OK = RepOutcome.completed
LIBRARY = [
    *rec("pr", 180, is_pr=True, block="A", recorded_on="2026-01-02"),
    *rec("heavier", 185, F),
    *rec("five", 165, OK, OK, OK, OK, OK, block="B"),
    *rec("paused", 165, OK, OK, variation="paused", block="B"),
    *rec("bench", 180, lift="bench"),
    *rec("synthetic", 300, demo=True, is_pr=True),
]


def run(id, rep=1, lib=LIBRARY):
    s = next(p for p in lib if p.rec.id == id and p.rep.index == rep)
    return {x.kind.value: x for x in suggest(s, lib)}


def refs(x):
    return [(r.recording_id, r.rep) for r in x.request.references]


def test_failed_attempt():
    lib = [*LIBRARY, *rec("miss", 180, F, block="C")]
    out = run("miss", lib=lib)
    assert list(out)[0] == "success_vs_fail"
    assert refs(out["success_vs_fail"]) == [("pr", 1)] and "same 180 kg" in out["success_vs_fail"].why
    assert (
        refs(out["vs_pr"]) == [("pr", 1)]
        and "marked" in out["vs_pr"].why
        and "2026-01-02" in out["vs_pr"].why
    )
    assert refs(out["same_load"]) == [("pr", 1)] and "in A; this one is in C" in out["same_load"].why
    band = out["vs_reference"]
    assert band.request.mode == "reference_band" and len(refs(band)) == 6  # pr + five, paused left out
    assert "first_vs_last" not in out


def test_set_and_technique():
    out = run("five", 3)
    x = out["first_vs_last"]
    assert (x.request.subject.rep, refs(x)) == (5, [("five", 1)])
    assert refs(out["technique"]) == [("paused", 2)] and "Both are 165 kg" in out["technique"].why
    x = out["success_vs_fail"]  # the missed rep is always the subject
    assert x.request.subject.recording_id == "heavier" and refs(x) == [("five", 3)] and "12.1 %" in x.why
    assert ("five", 3) not in refs(out["vs_reference"])


def test_the_best_rep_has_no_pr_to_chase():
    assert "vs_pr" not in run("pr")
    assert "vs_pr" not in run("top", lib=[*rec("top", 200), *rec("other", 190)])
    assert "vs_pr" in run("top", lib=[*rec("top", 200, F), *rec("other", 190)])


def test_never_mixes_lifts_or_demo_and_invents_nothing():
    for id in ("bench", "synthetic"):
        assert run(id) == {}
    lib = [*rec("a", None), *rec("b", None)]
    out = run("a", lib=lib)
    assert out == {}
    lib = [*rec("a", 100), *rec("b", 140), *rec("c", 120)]
    assert "heaviest completed rep" in run("a", lib=lib)["vs_pr"].why and refs(
        run("a", lib=lib)["vs_pr"]
    ) == [("b", 1)]
