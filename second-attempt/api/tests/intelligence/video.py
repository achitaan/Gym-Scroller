"""A filmed set with chosen measurements, for exercising the experiment logic."""
from datetime import UTC, date, datetime

from second_attempt.contracts import (
    Basis,
    Calibration,
    FailureAnalysis,
    FailureHypothesis,
    FailurePattern,
    Lift,
    Measure,
    PhaseSpan,
    QualityIssue,
    Rep,
    RepOutcome,
    SetAnalysis,
    SetMetrics,
    Trajectory,
    VideoMeta,
)

from .builders import START


def analysis(pattern: FailurePattern, *, id: str = "a1", day: date = START, likelihood: float = 0.7,
             speed: float | None = 0.2, load: float | None = 170, blocking: bool = False,
             lift: Lift = Lift.squat) -> SetAnalysis:
    none = Measure.missing("m", "Not set in this test.")
    sticking = none if speed is None else Measure(value=speed, unit="m/s", sigma=0.01, confidence=0.8,
                                                          basis=Basis.measured)
    rep = Rep(index=1, eccentric=None, concentric=PhaseSpan(start_s=0, end_s=1), outcome=RepOutcome.completed,
              outcome_confidence=0.9, mean_velocity=none, peak_velocity=none, rom=none, eccentric_duration=none,
              concentric_duration=none, pause_duration=none, sticking_velocity=sticking, sticking_height=none,
              path_deviation=none, depth=none)
    issues = [QualityIssue(code="no_scale", severity="blocking", message="Tap the plate.")] if blocking else []
    return SetAnalysis(
        id=id, created_at=datetime(day.year, day.month, day.day, 18, tzinfo=UTC), lift=lift, load_kg=load,
        video=VideoMeta(width=720, height=1280, fps=30, duration_s=10, analysed_fps=30),
        calibration=Calibration(method="none"),
        trajectory=Trajectory(t=[], x_m=None, y_m=None, v_mps=None, v_sigma_mps=None, a_mps2=None,
                              x_px=[], y_px=[], tracked=[]),
        reps=[rep], metrics=SetMetrics(reps_detected=1, velocity_loss=none, best_mean_velocity=none,
                                       rom_variability=none, tracking_coverage=1),
        issues=issues, comparison=None, reconstruction=None,
        failure=FailureAnalysis(summary="", limits=["One camera angle."], hypotheses=[
            FailureHypothesis(pattern=pattern, title="The bar slows most in the middle", explanation="",
                              likelihood=likelihood, evidence=[])]))
