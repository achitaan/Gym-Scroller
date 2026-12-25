"""Shared contracts. The ONLY module every other module may import from freely.

Rules
- SI units everywhere (kg, m, s, degrees). Imperial exists only at the UI edge.
- A value that was not measured is ``None`` with a reason, never a placeholder.
- Every derived number travels as ``Measure`` (value + 1-sigma + confidence + basis).
- ``web/src/contracts.gen.ts`` is generated from here: ``make contracts``.
"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", ser_json_inf_nan="null")


Unit01 = Annotated[float, Field(ge=0, le=1)]


# ---------- primitives ----------
class Lift(StrEnum):
    squat = "squat"
    bench = "bench"
    deadlift = "deadlift"


class UnitSystem(StrEnum):
    metric = "metric"
    imperial = "imperial"


class Basis(StrEnum):
    measured = "measured"        # read off tracked pixels with a metric scale
    estimated = "estimated"      # model based (e1RM, monocular 3D, ...)
    logged = "logged"            # typed by the user in Hevy
    unavailable = "unavailable"


class Measure(Contract):
    value: float | None
    unit: str
    sigma: float | None = None            # 1-sigma uncertainty, same unit
    confidence: Unit01 = 0.0
    basis: Basis = Basis.unavailable
    reason: str | None = None             # REQUIRED in practice when value is None

    @classmethod
    def missing(cls, unit: str, reason: str) -> Measure:
        return cls(value=None, unit=unit, reason=reason)


# ---------- training log (normalised from Hevy) ----------
class SetType(StrEnum):
    normal = "normal"
    warmup = "warmup"
    dropset = "dropset"
    failure = "failure"


class LoggedSet(Contract):
    index: int
    type: SetType = SetType.normal
    weight_kg: float | None = None
    reps: int | None = None
    rpe: float | None = None
    distance_m: float | None = None
    duration_s: float | None = None


class LoggedExercise(Contract):
    index: int
    template_id: str
    title: str
    notes: str | None = None
    superset_id: int | None = None
    sets: list[LoggedSet]


class Workout(Contract):
    id: str
    title: str
    start_time: datetime
    end_time: datetime | None = None
    updated_at: datetime | None = None
    exercises: list[LoggedExercise]


class ExerciseTemplate(Contract):
    id: str
    title: str
    type: str
    primary_muscle: str | None = None
    secondary_muscles: list[str] = []
    equipment: str | None = None
    is_custom: bool = False
    lift: Lift | None = None              # which competition lift it maps to, if any


class RoutineSet(Contract):
    type: SetType = SetType.normal
    weight_kg: float | None = None
    reps: int | None = None
    rep_range_start: int | None = None
    rep_range_end: int | None = None
    distance_m: float | None = None
    duration_s: float | None = None
    custom_metric: float | None = None


class RoutineExercise(Contract):
    template_id: str
    title: str
    superset_id: int | None = None
    rest_s: int | None = None
    notes: str | None = None
    sets: list[RoutineSet]


class Routine(Contract):
    id: str
    title: str
    folder_id: int | None = None
    notes: str | None = None
    updated_at: datetime | None = None
    exercises: list[RoutineExercise]


class BodyWeight(Contract):
    day: date
    weight_kg: float


# ---------- vision output: what leaves the phone (numbers, never pixels) ----------
class Point2(Contract):
    x: float                              # pixels, origin top-left
    y: float
    score: Unit01


class BarSample(Contract):
    """Plate centre in one frame. score 0 => not seen; x/y then None."""
    x: float | None
    y: float | None
    radius: float | None = None           # plate radius in pixels
    score: Unit01


class Point3(Contract):
    x: float                              # metres, hip-centred, y DOWN (BlazePose world)
    y: float
    z: float
    score: Unit01


class TrackedFrame(Contract):
    t: float                              # media timestamp in seconds
    bar: BarSample
    pose: list[Point2] | None = None      # 33 BlazePose landmarks or None
    world: list[Point3] | None = None     # 33 BlazePose world landmarks or None


class Calibration(Contract):
    method: Literal["plate_diameter", "manual", "none"]
    metres_per_pixel: float | None = None
    sigma_rel: float | None = None        # relative 1-sigma of the scale
    plate_diameter_m: float | None = 0.45


class VideoMeta(Contract):
    width: int
    height: int
    fps: float
    duration_s: float
    analysed_fps: float


class TrackedSet(Contract):
    """THE hand-off from vision (browser or server) to analysis."""
    lift: Lift
    video: VideoMeta
    calibration: Calibration
    frames: list[TrackedFrame] = Field(max_length=7200)
    pose_model: str | None = None
    bar_model: str | None = None
    runtime: str                          # e.g. "onnxruntime-web/wasm"
    recorded_at: datetime | None = None


# ---------- analysis ----------
class Trajectory(Contract):
    """Bar path resampled to a uniform clock. Height is up-positive."""
    t: list[float]
    x_m: list[float] | None               # horizontal, None when uncalibrated
    y_m: list[float] | None               # vertical, up positive
    v_mps: list[float] | None             # vertical velocity
    v_sigma_mps: list[float] | None
    a_mps2: list[float] | None
    x_px: list[float]
    y_px: list[float]                     # up positive, pixels
    tracked: list[bool]                   # False = interpolated gap


class PhaseSpan(Contract):
    start_s: float
    end_s: float


class RepOutcome(StrEnum):
    completed = "completed"
    failed = "failed"
    uncertain = "uncertain"


class Rep(Contract):
    index: int                            # 1-based
    eccentric: PhaseSpan | None
    concentric: PhaseSpan
    outcome: RepOutcome
    outcome_confidence: Unit01
    mean_velocity: Measure                # m/s
    peak_velocity: Measure                # m/s
    rom: Measure                          # m
    eccentric_duration: Measure           # s
    concentric_duration: Measure          # s
    pause_duration: Measure               # s
    sticking_velocity: Measure            # m/s at the sticking point
    sticking_height: Measure              # % of concentric ROM
    path_deviation: Measure               # m, max horizontal drift in concentric
    angles_at_sticking: dict[str, Measure] = {}   # knee, hip, elbow, torso (deg)
    depth: Measure                        # squat: hip crease minus knee, m, + = below. else missing


class SetMetrics(Contract):
    reps_detected: int
    velocity_loss: Measure                # %
    best_mean_velocity: Measure           # m/s
    rom_variability: Measure              # % CV of ROM
    tracking_coverage: Unit01             # share of frames with the bar actually seen


class QualityIssue(Contract):
    # short_clip | low_coverage | no_scale | scale_implausible | noisy_track | rep_hidden | camera_motion | off_axis
    # | no_pose | no_reps
    code: str
    severity: Literal["info", "warn", "blocking"]
    message: str                          # user-readable, says how to fix it


class Evidence(Contract):
    text: str
    source: Literal["video", "hevy", "model"]
    ref: str | None = None                # "rep:3", "workout:<id>", ...
    value: Measure | None = None


class FailurePattern(StrEnum):
    grind_sticking = "grind_sticking"         # deep sticking region, rest is fine
    fatigue_decay = "fatigue_decay"           # velocity decays rep over rep
    bar_drift = "bar_drift"                   # horizontal drift grows
    hips_rise_first = "hips_rise_first"       # torso pitches while bar stalls
    short_rom = "short_rom"                   # ROM shrinks
    load_jump = "load_jump"                   # from history: too big a jump
    inconclusive = "inconclusive"


class FailureHypothesis(Contract):
    pattern: FailurePattern
    title: str
    explanation: str
    likelihood: Unit01                    # relative support, NOT a calibrated probability
    evidence: list[Evidence]
    counter_evidence: list[Evidence] = []


class FailureAnalysis(Contract):
    hypotheses: list[FailureHypothesis]   # sorted, best first
    summary: str
    limits: list[str]
    settled: bool = False                 # the first one is clearly ahead; never claimed for sets analysed before this
    runner_up: FailurePattern | None = None         # not settled: another explanation with at least half its support
    open_because: str | None = None       # one full sentence for the user; None when settled or "inconclusive" leads


class RepComparison(Contract):
    reference_label: str
    reference_rep: int
    subject_rep: int
    dtw_distance: float                   # normalised-velocity units per path step
    dtw_path: list[tuple[int, int]]       # index pairs on the common 0..100 grid
    grid: list[float]                     # % concentric time
    reference_velocity: list[float | None]
    subject_velocity: list[float | None]
    velocity_sigma: list[float | None]
    diverges_at: Measure                  # % of ROM where the gap exceeds noise
    summary: str


class SkeletonFrame(Contract):
    t: float
    joints: list[tuple[float, float, float] | None]  # 33 joints; metres; x right, y UP, z toward camera
    bar: tuple[float, float, float] | None


class Reconstruction(Contract):
    """Monocular 3D. Depth is ESTIMATED: UI must label it so."""
    frames: list[SkeletonFrame]
    bones: list[tuple[int, int]]
    basis: Basis = Basis.estimated
    note: str


class SetAnalysis(Contract):
    id: str
    created_at: datetime
    lift: Lift
    load_kg: float | None
    is_demo: bool = False
    linked_workout_id: str | None = None
    linked_exercise_index: int | None = None
    linked_set_index: int | None = None
    video: VideoMeta
    calibration: Calibration
    trajectory: Trajectory
    reps: list[Rep]
    metrics: SetMetrics
    issues: list[QualityIssue]
    comparison: RepComparison | None      # last/failed rep vs best rep of the set or history
    failure: FailureAnalysis
    reconstruction: Reconstruction | None


class AnalyseRequest(Contract):
    tracked: TrackedSet
    load_kg: float | None = None
    linked_workout_id: str | None = None
    linked_exercise_index: int | None = None
    linked_set_index: int | None = None


# ---------- intelligence ----------
class E1RMPoint(Contract):
    day: date
    workout_id: str
    e1rm: Measure                         # kg, estimated
    weight_kg: float
    reps: int
    rpe: float | None = None


class TrendVerdict(StrEnum):
    improving = "improving"
    flat = "flat"
    declining = "declining"
    not_enough_data = "not_enough_data"


class LiftProgress(Contract):
    lift: Lift
    template_ids: list[str]
    points: list[E1RMPoint]
    fitted: list[tuple[date, float, float, float]]   # day, mean, low, high (80% band)
    current_e1rm: Measure
    slope_kg_per_week: Measure
    verdict: TrendVerdict
    verdict_reason: str
    change_points: list[date] = []
    change_words: list[str] = []          # which way the trend turned at each change point: "from rising to level"
    missed_sets: int = 0


class SimilarSet(Contract):
    workout_id: str
    workout_title: str
    day: date
    exercise_title: str
    set: LoggedSet
    similarity: Unit01
    why: str


class ExperimentStatus(StrEnum):
    proposed = "proposed"
    running = "running"
    ready_to_read = "ready_to_read"
    concluded = "concluded"
    abandoned = "abandoned"


class ExperimentVerdict(StrEnum):
    supported = "supported"
    not_supported = "not_supported"
    inconclusive = "inconclusive"


class ExperimentArm(Contract):
    label: str
    instruction: str                      # what the lifter does


class ExperimentObservation(Contract):
    day: date
    arm: Literal["baseline", "intervention"]
    value: float
    source_ref: str                       # "workout:<id>" / "analysis:<id>"


class ExperimentResult(Contract):
    verdict: ExperimentVerdict
    effect: Measure                       # intervention minus baseline
    probability_better: Unit01 | None     # permutation / bootstrap based
    n_baseline: int
    n_intervention: int
    explanation: str
    method: str


class RoutineChange(Contract):
    """One atomic edit. Server re-derives the full routine from a fresh GET before writing."""
    kind: Literal["add_exercise", "add_set", "update_set", "remove_set", "set_note"]
    exercise_index: int | None = None
    set_index: int | None = None
    template_id: str | None = None
    title: str | None = None
    set: RoutineSet | None = None
    sets: list[RoutineSet] | None = None
    note: str | None = None
    rationale: str


class RoutineProposal(Contract):
    id: str
    routine_id: str
    routine_title: str
    before: Routine
    after: Routine
    changes: list[RoutineChange]
    reason: str
    status: Literal["pending", "applied", "rejected", "stale"]
    is_demo: bool = False
    created_at: datetime
    experiment_id: str | None = None
    suggested_by: str | None = None       # the AI app that suggested it; None when the user or the rules did
    connection_id: str | None = None      # its connection: names can be alike, so only this says whose it is
    cautions: list[str] = []              # in our words, for the user to read before Apply; set by the server only


class AppliedEdit(Contract):
    """A routine that got the change of a test through Apply. Clients see only those that still have it."""
    routine_id: str
    routine_title: str
    exercises: dict[str, int]             # template id: how often it was in the routine after Apply


class Experiment(Contract):
    id: str
    lift: Lift
    question: str                         # "Do 2 s paused squats raise my sticking-point speed?"
    hypothesis: str
    pattern: FailurePattern
    metric: Literal["e1rm", "sticking_velocity", "mean_velocity_at_load", "path_deviation", "rom_variability"]
    metric_label: str
    unit: str
    higher_is_better: bool
    minimum_effect: float                 # pre-registered smallest change that matters
    baseline: ExperimentArm
    intervention: ExperimentArm
    sessions_per_arm: int
    status: ExperimentStatus
    started_on: date | None = None
    observations: list[ExperimentObservation] = []
    result: ExperimentResult | None = None
    changes: list[RoutineChange] = []     # suggested routine edits, not yet applied
    evidence: list[Evidence] = []
    source_analysis_id: str | None = None
    is_demo: bool = False
    created_at: datetime
    suggested_by: str | None = None       # as in RoutineProposal
    connection_id: str | None = None
    cautions: list[str] = []              # as in RoutineProposal, about the loads in `changes`
    applied_to: list[AppliedEdit] = []    # set by the server only
    suggested_reason: str | None = None   # that app's own words, never mixed into ours
    takes: str | None = None              # how long at the logged pace, as designed; None when the log cannot say


class Attempt(Contract):
    lift: Lift
    number: Literal[1, 2, 3]
    weight_kg: float
    p_make: Unit01


class MeetRequest(Contract):
    lifts: list[Lift] = [Lift.squat, Lift.bench, Lift.deadlift]
    strategy: Literal["safe", "balanced", "aggressive"] = "balanced"
    bodyweight_kg: float | None = None
    sex: Literal["male", "female"] | None = None    # for DOTS only; optional
    increment_kg: float = 2.5
    overrides_kg: dict[Lift, list[float]] = {}      # user-typed attempts to evaluate
    missed_openers: dict[Lift, int] = {}            # live "what now?" replan
    miss_reasons: dict[Lift, Literal["strength", "technical"]] = {}  # why; without an answer strength is assumed
    simulations: int = Field(default=20000, ge=1000, le=100000)


class Fork(Contract):
    """What to take after an attempt, for both of its results. These chances count that result, ``attempts`` do not."""
    lift: Lift
    after: Literal[1, 2]
    if_made: Attempt
    if_missed: Attempt


class MeetPlan(Contract):
    attempts: list[Attempt]
    expected_total_kg: float
    total_p10_kg: float
    total_p50_kg: float
    total_p90_kg: float
    p_bomb_out: Unit01
    histogram: list[tuple[float, float]]             # total, probability mass
    dots_p50: float | None
    strength: dict[Lift, Measure]
    assumptions: list[str]
    missing_lifts: list[Lift]
    forks: list[Fork] = []                           # one for every planned attempt that another one follows


class Recommendation(Contract):
    id: str
    title: str                            # imperative, <= 60 chars
    body: str
    priority: int                         # 1 = do this first
    lift: Lift | None
    kind: Literal["film", "experiment", "load", "deload", "technique", "log_better", "meet"]
    evidence: list[Evidence]
    confidence: Unit01
    limits: list[str]
    action: Literal["open_film", "open_experiment", "open_meet", "open_proposal", "none"] = "none"
    experiment: Experiment | None = None  # draft; persisted only if the user accepts


class CoachBrief(Contract):
    generated_at: datetime
    headline: str
    recommendations: list[Recommendation]
    data_window_days: int
    workouts_considered: int
    steps: list[str]                      # agent trace: what was looked at, in order


# ---------- the call: who knows this lifter best ----------
class Caller(Contract):
    by: Literal["you", "app", "ai"]
    name: str | None = None               # an AI app's own name, for display only, else None
    id: str | None = None                 # what tells AI apps apart, whatever they call themselves
    address: str | None = None            # where that app returns to after signing in


class CallGuess(Contract):
    """One caller's chance that the lifter makes the set. Given once and never changed."""
    caller: Caller
    p_make: Annotated[float, Field(ge=0.01, le=0.99)]
    given_at: datetime
    reason: str | None = None             # an AI app's own words, or what weakens the app's number
    estimate: Measure | None = None       # app only: the lifter's max as estimated when the call was made
    needs_kg: float | None = None         # app only: the max this set asks for
    counts: bool = True                   # False when the workout that settled the call had already begun


class Call(Contract):
    """A set the lifter plans, and who said what about it. Settled from the Hevy log.

    While the lifter's own number is missing, ``guesses`` stays empty and ``called`` only says who has a number.
    """
    id: str
    created_at: datetime
    lift: Lift
    weight_kg: float
    reps: int
    status: Literal["open", "made", "missed", "void"]
    needs_your_number: bool
    called: list[Caller]
    guesses: list[CallGuess] = []
    app_declines: str | None = None       # why the app takes no part; None when it does
    closest: list[Caller] = []            # once settled; more than one on a tie
    workout_id: str | None = None         # the workout that settled it
    settled_on: datetime | None = None
    settled_set: LoggedSet | None = None  # the set that decided it
    note: str | None = None               # why it counts the way it does, when that is not plain
    open_until: datetime
    is_demo: bool = False


class CallDuel(Contract):
    """Two callers compared on the calls both of them made in time, and on no others."""
    a: Caller
    b: Caller
    calls: int
    a_off: float | None                   # points from 0 to 100, lower is better; None before there are enough calls
    b_off: float | None
    closer: Caller | None                 # None while luck could explain the difference
    reading: str


class RecentTopSet(Contract):
    lift: Lift
    weight_kg: float
    reps: int
    day: date


class CallBoard(Contract):
    calls: list[Call]                     # newest first
    duels: list[CallDuel]
    recent_sets: list[RecentTopSet]       # starting values for a new call: what the lifter lifted, never more
    no_number: dict[Lift, str]            # lifts the app cannot call yet, each with the reason
    nothing_to_call: str | None           # what the log has to hold first, when that is every lift
    days_to_settle: int
    enough_calls: int                     # shared settled calls needed before two callers are compared


class ReplayedSet(Contract):
    day: date
    lift: Lift
    weight_kg: float
    reps: int
    p_make: Unit01
    made: bool


class ReplayBin(Contract):
    low: Unit01
    high: Unit01
    said: Unit01                          # mean chance given to the sets in this row
    sets: int
    made: int


class CallReplay(Contract):
    """How the app would have called heavy sets already in the log, each from the sessions before it."""
    sets: int
    made: int
    since: date | None
    capped: bool                          # older sets were left out
    reading: str
    bins: list[ReplayBin]                 # empty when there is too little to judge the app by
    misses: list[ReplayedSet]             # newest first
    against_the_odds: list[ReplayedSet]   # made although the app gave them less than an even chance
    limits: list[str]


# ---------- account ----------
class Session(Contract):
    authenticated: bool
    is_demo: bool = False
    username: str | None = None
    profile_pic: str | None = None
    units: UnitSystem = UnitSystem.metric
    hevy_configured: bool                 # False => server has no OAuth client; UI explains
    body_measurements_consent: bool = False
    last_sync_at: datetime | None = None
    workout_count: int = 0
    csrf_token: str | None = None


# ---------- the user's own Claude or ChatGPT ----------
AiKind = Literal["claude", "chatgpt", "other"]     # from where the sign-in returns to, never from the name an app gives


class AiRequest(Contract):
    """An AI app asks to be connected. What the consent page shows."""
    id: str
    app_name: str                         # chosen by the app itself, so not proof of anything
    kind: AiKind
    returns_to: str                       # host the browser goes to after the decision
    on_this_computer: bool                # returns to localhost: some program on the user's own machine
    asks_training: bool                   # False when the app asked for filmed sets only
    training_blocked: str | None = None   # why training data cannot be shared with this app; None when it can
    expires_at: datetime


class AiDecision(Contract):
    share_training: bool = False


class AiRedirect(Contract):
    redirect_to: str


class AiConnection(Contract):
    id: str
    app_name: str
    kind: AiKind
    returns_to: str
    shares_training: bool
    created_at: datetime
    last_used_at: datetime | None = None


class CoachNote(Contract):
    """Words by the user's AI app. The evidence is read from the user's own data, never copied from the AI."""
    id: str
    created_at: datetime
    author: str                           # app_name of the connection that wrote it
    author_kind: AiKind
    connection_id: str = ""               # the connection that wrote it, the only one that may correct it
    title: str
    body: str
    evidence: list[Evidence]
    lift: Lift | None = None
    analysis_id: str | None = None
    experiment_id: str | None = None
    is_demo: bool = False


class AiOverview(Contract):
    server_url: str                       # what the user pastes into Claude or ChatGPT
    reachable: bool                       # False on http or localhost: Claude and ChatGPT cannot reach this server
    connections: list[AiConnection]
    notes: list[CoachNote]                # newest first
    training_kinds: list[AiKind]          # apps that may receive training data on this account
    filmed_sets: int                      # how many the user has; without one the page offers the example


class SyncResult(Contract):
    workouts: int
    templates: int
    routines: int
    body_weights: int
    finished_at: datetime
    partial: bool = False
    message: str | None = None


class ApiError(Contract):
    code: str
    message: str
