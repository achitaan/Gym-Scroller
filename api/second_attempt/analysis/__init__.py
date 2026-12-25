"""Pure analysis: tracked numbers in, measurements with uncertainty out. No I/O."""
from __future__ import annotations

from datetime import datetime

from second_attempt.analysis.biomechanics import measure_reps
from second_attempt.analysis.comparison import compare
from second_attempt.analysis.failure import explain
from second_attempt.analysis.quality import find_issues, scale_problem
from second_attempt.analysis.reconstruction import reconstruct
from second_attempt.analysis.segmentation import segment
from second_attempt.analysis.trajectory import build_trajectory, fit_bar
from second_attempt.contracts import (
    AnalyseRequest,
    Calibration,
    Rep,
    SetAnalysis,
    SetMetrics,
    SimilarSet,
    TrackedSet,
    Trajectory,
)


def _measure(tracked: TrackedSet, trajectory: Trajectory) -> tuple[list[Rep], SetMetrics]:
    fit = fit_bar(tracked)
    return measure_reps(tracked, trajectory, segment(trajectory, tracked.lift, fit.noise if fit else 0.0))


def analyse_set(req: AnalyseRequest, *, id: str, now: datetime, reference: SetAnalysis | None = None,
                history: list[SimilarSet] = []) -> SetAnalysis:  # noqa: B006 - never mutated
    tracked = req.tracked
    trajectory = build_trajectory(tracked)
    reps, metrics = _measure(tracked, trajectory)
    bad_scale = scale_problem(tracked, reps)
    if bad_scale:
        unscaled = Calibration(method="none", plate_diameter_m=tracked.calibration.plate_diameter_m)
        tracked = tracked.model_copy(update={"calibration": unscaled})
        trajectory = build_trajectory(tracked)
        reps, metrics = _measure(tracked, trajectory)
    issues = find_issues(tracked, reps)
    if bad_scale:
        issues = [bad_scale] + [i for i in issues if i.code != "no_scale"]
    usable_reference = reference if reference is not None and reference.lift == tracked.lift else None
    comparison = compare(trajectory, reps, usable_reference)
    return SetAnalysis(
        id=id, created_at=now, lift=tracked.lift, load_kg=req.load_kg, linked_workout_id=req.linked_workout_id,
        linked_exercise_index=req.linked_exercise_index, linked_set_index=req.linked_set_index,
        video=tracked.video, calibration=tracked.calibration, trajectory=trajectory, reps=reps, metrics=metrics,
        issues=issues, comparison=comparison, reconstruction=reconstruct(tracked, trajectory),
        failure=explain(tracked.lift, trajectory, reps, metrics, comparison, req.load_kg, history, issues))


__all__ = ["analyse_set"]
