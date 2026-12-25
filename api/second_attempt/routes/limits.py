"""How much one request and one account may store. The body limit alone would let a script fill the disk.

The sizes are set here, on what a browser sends, and not on the shared contracts: those also read what is stored
already, and nothing that was once accepted may become unreadable. Our own drafts stay well under half of these lengths.
"""
from __future__ import annotations

from typing import Annotated

from pydantic import ConfigDict, Field

from ..contracts import (
    Evidence,
    Experiment,
    ExperimentArm,
    ExperimentObservation,
    Measure,
    RoutineChange,
    RoutineSet,
    TrackedSet,
)
from ..errors import AppError, invalid
from ..storage import Repo

MAX_FILMED_SETS, MAX_FILMED_SETS_DEMO = 200, 25     # up to 3 MB each; a demo is gone after a day
MAX_FILM_S = 600.0          # the bar path is stored on an even clock, so a late frame costs as much as a long film
MAX_TESTS = 100
MAX_WAITING_TESTS = 20      # suggested or drafted and not started
MAX_EDITS = 100
MAX_CHANGES = 20            # in one edit
SPARE = 20                  # deleted at once when a table is full, so that not every request has to

FINITE = ConfigDict(allow_inf_nan=False)            # neither JSON nor PostgreSQL can hold the others
Label = Annotated[str, Field(max_length=200)]
Text = Annotated[str, Field(max_length=1000)]
Position = Annotated[int, Field(ge=0, le=1000)]
Count = Annotated[int, Field(ge=0, le=10_000)]
Amount = Annotated[float, Field(ge=0, le=1_000_000)]


class SetIn(RoutineSet):
    model_config = FINITE
    weight_kg: Amount | None = None
    reps: Count | None = None
    rep_range_start: Count | None = None
    rep_range_end: Count | None = None
    distance_m: Amount | None = None
    duration_s: Amount | None = None
    custom_metric: Amount | None = None


class ChangeIn(RoutineChange):
    exercise_index: Position | None = None
    set_index: Position | None = None
    template_id: Label | None = None
    title: Label | None = None
    set: SetIn | None = None
    sets: Annotated[list[SetIn], Field(max_length=20)] | None = None
    note: Text | None = None
    rationale: Text


class _MeasureIn(Measure):
    model_config = FINITE
    unit: Label
    reason: Text | None = None


class _EvidenceIn(Evidence):
    text: Text
    ref: Label | None = None
    value: _MeasureIn | None = None


class _ArmIn(ExperimentArm):
    label: Label
    instruction: Text


class _ObservationIn(ExperimentObservation):
    model_config = FINITE
    source_ref: Label


class ExperimentIn(Experiment):
    """A draft as our own design made it and the browser sends it back."""
    model_config = FINITE
    question: Text
    hypothesis: Text
    metric_label: Label
    unit: Label
    minimum_effect: float
    baseline: _ArmIn
    intervention: _ArmIn
    sessions_per_arm: Annotated[int, Field(ge=1, le=100)]
    observations: Annotated[list[_ObservationIn], Field(max_length=400)] = []
    changes: Annotated[list[ChangeIn], Field(max_length=MAX_CHANGES)] = []
    evidence: Annotated[list[_EvidenceIn], Field(max_length=20)] = []
    source_analysis_id: Label | None = None
    suggested_by: Label | None = None
    suggested_reason: Text | None = None
    takes: Label | None = None


def check_film(tracked: TrackedSet) -> None:
    times = [f.t for f in tracked.frames]
    about = [v for part in (tracked.video, tracked.calibration) for v in vars(part).values() if type(v) in (int, float)]
    if not all(abs(number) <= 1e9 for number in [*times, *about]):      # not true of nan either
        raise invalid("This clip has a number in it that makes no sense. Track the video again.")
    if times and max(times) - min(times) > MAX_FILM_S:
        raise invalid(f"A clip can be up to {MAX_FILM_S / 60:.0f} minutes long. Trim it to one set.")


async def room_for_film(repo: Repo, is_demo: bool) -> None:
    most = MAX_FILMED_SETS_DEMO if is_demo else MAX_FILMED_SETS
    if await repo.analysis_count() >= most:
        raise AppError(409, "too_many", f"You have {most} filmed sets here, and that is the most one account can keep. "
                                        "Delete one you no longer need.")


async def room_for_test(repo: Repo) -> None:
    """Makes room by deleting tests that were turned down before they began. Those hold nothing."""
    if await repo.experiment_count() < MAX_WAITING_TESTS:
        return
    stored = await repo.experiments()
    if sum(e.status == "proposed" for e in stored) >= MAX_WAITING_TESTS:
        raise AppError(409, "too_many", f"{MAX_WAITING_TESTS} tests already wait for you. Start one or turn some down "
                                        "on the Tests page first.")
    if len(stored) >= MAX_TESTS:
        unused = [e.id for e in reversed(stored) if e.status == "abandoned" and e.started_on is None]
        if not unused:
            raise AppError(409, "too_many", f"You have {MAX_TESTS} tests here, and that is the most one account can "
                                            "keep.")
        await repo.delete_experiments(unused[:SPARE])


async def room_for_edit(repo: Repo) -> None:
    """Makes room by deleting the oldest edits: first those that never reached Hevy, then applied ones, whose content is
    in Hevy anyway. What an AI app suggested stays until the user has decided."""
    if await repo.proposal_count() < MAX_EDITS:
        return
    oldest = [p for p in reversed(await repo.proposals()) if not (p.suggested_by and p.status == "pending")]
    await repo.delete_proposals([p.id for p in sorted(oldest, key=lambda p: p.status == "applied")[:SPARE]])
