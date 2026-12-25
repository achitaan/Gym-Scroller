"""Which comparisons are worth offering for one rep. Only facts from the user's own metadata and reps."""

from __future__ import annotations

from dataclasses import dataclass

from second_attempt.contracts import RepOutcome
from second_attempt.ghost.contracts import (
    CompareRequest,
    ComparisonKind,
    GhostRep,
    Recording,
    RepRef,
    Suggestion,
    SyncMode,
)

SAME_LOAD = 0.025
COMPARABLE_LOAD = 0.10
MIN_BAND = 3
MAX_BAND = 30
_EPS = 1e-9


@dataclass(frozen=True)
class Item:
    rec: Recording
    rep: GhostRep

    @property
    def load(self) -> float | None:
        return self.rec.meta.load_kg

    @property
    def ref(self) -> RepRef:
        return RepRef(recording_id=self.rec.id, rep=self.rep.index)

    @property
    def done(self) -> bool:
        return self.rep.outcome == RepOutcome.completed

    @property
    def day(self) -> str:
        return self.rec.meta.recorded_on or self.rec.created_at.date().isoformat()

    @property
    def variation(self) -> str:
        return (self.rec.meta.variation or "").strip()

    @property
    def block(self) -> str:
        return (self.rec.meta.block or "").strip()

    @property
    def name(self) -> str:
        return f"{self.rec.meta.label}, rep {self.rep.index}"


def kg(load: float | None) -> str:
    return "unknown load" if load is None else f"{load:g} kg"


def _when(it: Item) -> str:
    """Only state a date the user gave us; the upload time is not the training date."""
    return f" on {it.rec.meta.recorded_on}" if it.rec.meta.recorded_on else ""


def _apart(a: Item, b: Item) -> float:
    if not a.load or not b.load:
        return float("inf")
    return abs(a.load - b.load) / a.load


def _make(
    kind: ComparisonKind, mode: SyncMode, title: str, why: str, s: Item, refs: list[Item]
) -> Suggestion:
    req = CompareRequest(kind=kind, mode=mode, subject=s.ref, references=[r.ref for r in refs])
    return Suggestion(kind=kind, title=title, why=why, request=req)


def suggest(subject: Item, pool: list[Item]) -> list[Suggestion]:
    """``pool`` holds every analysed rep of the owner, the subject's own recording included."""
    s = subject
    pool = [
        p
        for p in pool
        if p.rec.meta.lift == s.rec.meta.lift and p.rec.is_demo == s.rec.is_demo and p.ref != s.ref
    ]
    others = [p for p in pool if p.rec.id != s.rec.id]
    # stable sorts: newest first, then prefer the same variation, then reps that need no review
    others.sort(key=lambda p: p.day, reverse=True)
    others.sort(key=lambda p: (p.rep.needs_review, p.variation != s.variation))
    out = [
        f(s, pool, others) for f in (_success_vs_fail, _vs_pr, _first_vs_last, _same_load, _technique, _band)
    ]
    if s.rep.outcome != RepOutcome.failed:
        out[0], out[1] = out[1], out[0]
    return [x for x in out if x]


def _vs_pr(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    done = [p for p in others if p.done]
    marked = [p for p in done if p.rec.meta.is_pr]
    if marked:
        best = max(marked, key=lambda p: p.load or 0)
        why = f"You marked {best.rec.meta.label} ({kg(best.load)}{_when(best)}) as a PR."
    else:
        done = [p for p in done if p.load]
        if not done:
            return None
        best = max(done, key=lambda p: p.load)
        why = f"{kg(best.load)}{_when(best)} is the heaviest completed rep you have filmed in another clip."
    if s.done and (s.rec.meta.is_pr or (s.load or 0) > (best.load or 0)):
        return None  # this rep IS the best: nothing to chase
    return _make(
        ComparisonKind.vs_pr, SyncMode.position, f"Against your best: {kg(best.load)}", why, s, [best]
    )


def _success_vs_fail(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    if s.rep.outcome == RepOutcome.uncertain:
        return None
    want = RepOutcome.failed if s.done else RepOutcome.completed
    cands = [p for p in others + [p for p in pool if p.rec.id == s.rec.id] if p.rep.outcome == want]
    if not cands:
        return None
    r = min(cands, key=lambda p: (_apart(s, p), p.rec.id == s.rec.id))
    d = _apart(s, r)
    if r.rec.id == s.rec.id:
        near = "from the same set"
    elif d == float("inf"):
        near = "but at least one load is unknown, so part of the gap may be load"
    elif d < 1e-6:
        near = f"at the same {kg(r.load)}"
    else:
        near = f"at {kg(r.load)}, {100 * d:.1f} % away from this load"
    if s.done:  # always read as "where did the missed rep fall behind"
        why = f"This rep was completed; the closest missed rep is {r.name}, {near}."
        s, r = r, s
    else:
        why = f"This rep was missed; the closest completed rep is {r.name}, {near}."
    return _make(ComparisonKind.success_vs_fail, SyncMode.position, "Made it vs missed it", why, s, [r])


def _first_vs_last(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    own = sorted([s, *(p for p in pool if p.rec.id == s.rec.id)], key=lambda p: p.rep.index)
    if len(own) < 2:
        return None
    first, last = own[0], own[-1]
    return _make(
        ComparisonKind.first_vs_last,
        SyncMode.real_time,
        f"Rep {first.rep.index} vs rep {last.rep.index}",
        f"First and last of the {len(own)} reps in this set, at the same load.",
        last,
        [first],
    )


def _same_load(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    cands = [p for p in others if _apart(s, p) <= SAME_LOAD + _EPS]
    if not cands:
        return None

    def other_block(p: Item) -> bool:
        return bool(p.block and s.block and p.block != s.block)

    r = min(
        cands, key=lambda p: (not other_block(p), p.day == s.day, not p.done, abs(p.rep.index - s.rep.index))
    )
    where = f"in {r.block}; this one is in {s.block}" if other_block(r) else f"in another clip{_when(r)}"
    d = _apart(s, r)
    same = "at the same load" if d < 1e-6 else f"within {100 * d:.1f} % of this load"
    return _make(
        ComparisonKind.same_load,
        SyncMode.position,
        f"Same load, other clip: {kg(r.load)}",
        f"{r.name} is {same}, {where}.",
        s,
        [r],
    )


def _technique(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    cands = [p for p in others if p.variation.lower() != s.variation.lower() and p.done]
    if not cands:
        return None
    r = min(cands, key=lambda p: (_apart(s, p), abs(p.rep.index - s.rep.index)))
    a, b = s.variation or "no variation tag", r.variation or "no variation tag"
    load = (
        "Both are " + kg(s.load)
        if s.load and s.load == r.load
        else f"Loads differ: {kg(s.load)} here, {kg(r.load)} there"
    )
    return _make(
        ComparisonKind.technique,
        SyncMode.phase,
        f"{a.capitalize()} vs {b}",
        f"The variation tags differ, the lift is the same. {load}.",
        s,
        [r],
    )


def _band(s: Item, pool: list[Item], others: list[Item]) -> Suggestion | None:
    cands = [p for p in pool if p.done and _apart(s, p) <= COMPARABLE_LOAD + _EPS]
    note = ""
    for keep, text in (
        (lambda p: not p.rep.needs_review, "some of these reps still need review"),
        (lambda p: p.variation.lower() == s.variation.lower(), "variations are mixed"),
    ):
        strict = [p for p in cands if keep(p)]
        if len(strict) >= MIN_BAND:
            cands = strict
        elif len(strict) < len(cands):
            note += f" Note: {text}."
    if len(cands) < MIN_BAND:
        return None
    cands = sorted(cands, key=lambda p: _apart(s, p))[:MAX_BAND]
    loads = [p.load for p in cands if p.load]
    span = kg(min(loads)) if min(loads) == max(loads) else f"{min(loads):g} to {kg(max(loads))}"
    return _make(
        ComparisonKind.vs_reference,
        SyncMode.reference_band,
        f"Against your usual: {len(cands)} reps",
        f"{len(cands)} completed reps of this lift within 10 % of {kg(s.load)} ({span}).{note}",
        s,
        cands,
    )
