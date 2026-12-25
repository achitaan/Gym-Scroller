"""Ghost Mode contracts. Extends the shared contracts; never redefines them.

INVARIANTS (tests enforce these; do not weaken)
1. ``t`` is always the raw media timestamp (seconds, container PTS). It is never warped,
   resampled in place, or replaced by index / fps.
2. Velocity and acceleration exist only in ``MotionSeries``, differentiated against raw ``t``.
   Alignment code may LOOK UP v/a at a raw time. It must never differentiate warped data.
3. Metres appear only when ``Scale.unit == "m"``, i.e. calibration passed ``calibration_sufficient``.
   Otherwise lengths are plate diameters ("plate") or pixels ("px"), and say so.
4. A gap is a gap: unseen frames carry state predicted/lost and inflated sigma, never fake certainty.
5. Pixel fields are y-DOWN (image). ``MotionSeries`` is y-UP. x is image-right in both.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field

from second_attempt.contracts import (
    Calibration,
    Contract,
    Lift,
    Measure,
    PhaseSpan,
    Point2,
    QualityIssue,
    RepOutcome,
    Unit01,
    VideoMeta,
)

# Relative 1-sigma scale error above which we refuse to print metres.
MAX_SIGMA_REL_FOR_METRES = 0.05

LengthUnit = Literal["m", "plate", "px"]


# ---------- tracking ----------
class TrackState(StrEnum):
    detected = "detected"      # an independent detector fired and agreed
    tracked = "tracked"        # flow / template match, no detector this frame
    predicted = "predicted"    # Kalman coast or smoother fill through occlusion: NOT an observation
    lost = "lost"              # x/y None
    manual = "manual"          # user click


OBSERVED = {TrackState.detected, TrackState.tracked, TrackState.manual}


class GhostFrame(Contract):
    i: int                                 # frame index in the analysed (served) video
    t: float                               # raw media time, s
    x: float | None                        # plate centre in ORIGINAL image px (draw this)
    y: float | None
    sx: float | None = None                # half-width / half-height of the plate ellipse, px
    sy: float | None = None
    sigma_px: float | None = None          # 1-sigma centre uncertainty, px, isotropic
    score: Unit01 = 0.0
    state: TrackState = TrackState.lost
    # camera-stabilised + perspective-corrected position, px of the reference frame, y down.
    # Motion is computed from these. Equal x/y when no correction applied.
    cx: float | None = None
    cy: float | None = None
    pose: list[Point2] | None = None       # 33 BlazePose landmarks in ORIGINAL px, or None


class CameraReport(Contract):
    compensated: bool
    max_shift_px: float                    # largest background translation removed
    max_rotation_deg: float = 0.0
    residual_px: float                     # RMS background residual after compensation
    inlier_ratio: Unit01 = 0.0
    note: str | None = None


class PerspectiveReport(Contract):
    corrected: bool
    method: Literal["none", "ellipse", "quad"]     # ellipse = plate aspect ratio; quad = 4 user points
    yaw_deg: float | None = None           # estimated camera yaw off the sagittal plane
    note: str | None = None


class ReviewSpan(Contract):
    """Where automatic tracking is not trustworthy; UI asks for a click here."""
    start_i: int
    end_i: int
    reason: Literal["low_score", "occluded", "jump", "lost", "ambiguous", "boundary"]
    suggested_i: int                       # most informative frame to click


class TrackCorrection(Contract):
    i: int
    x: float                               # original image px
    y: float
    radius: float | None = None


class RepOverride(Contract):
    """Manual rep boundaries, raw media seconds. Replaces the auto rep list entirely."""
    start_s: float
    end_s: float
    eccentric: PhaseSpan | None = None
    pause: PhaseSpan | None = None
    concentric: PhaseSpan
    outcome: RepOutcome = RepOutcome.completed


class Corrections(Contract):
    points: list[TrackCorrection] = []
    reps: list[RepOverride] | None = None
    # ("quad") image points of a real vertical-plane rectangle TL,TR,BR,BL and its size in metres
    quad: list[tuple[float, float]] | None = Field(default=None, min_length=4, max_length=4)
    quad_size_m: tuple[float, float] | None = None
    plate_diameter_m: float | None = Field(default=None, gt=0.1, lt=0.6)
    lost_spans: list[tuple[int, int]] = []         # user says: bar not visible here


class GhostTrack(Contract):
    video: VideoMeta
    calibration: Calibration
    camera: CameraReport
    perspective: PerspectiveReport
    frames: list[GhostFrame]
    review: list[ReviewSpan] = []
    issues: list[QualityIssue] = []
    coverage: Unit01                       # share of frames in OBSERVED states
    bar_model: str
    pose_model: str | None = None
    runtime_ms_per_frame: float | None = None


# ---------- motion (raw clock only) ----------
class Scale(Contract):
    unit: LengthUnit
    per_px: float                          # unit per corrected px
    sigma_rel: float                       # relative 1-sigma of per_px (0 for px)
    reason: str                            # why this unit, user-readable


class MotionSeries(Contract):
    """One sample per video frame between first and last observation. Raw timestamps."""
    scale: Scale
    i: list[int]
    t: list[float]
    x: list[float]                         # scale.unit, image-right positive, origin = first sample
    y: list[float]                         # scale.unit, UP positive, origin = lowest point
    vx: list[float]                        # unit/s
    vy: list[float]
    ay: list[float]                        # unit/s^2
    sigma_pos: list[float]                 # random (tracking) 1-sigma; scale error is separate
    sigma_v: list[float]
    sigma_a: list[float]
    observed: list[bool]                   # False = interpolated through a gap


class StickingRegion(Contract):
    start_s: float                         # first velocity peak
    min_s: float                           # velocity minimum
    end_s: float                           # velocity recovers (or rep end when failed)
    start_height: Unit01                   # fraction of concentric ROM
    min_height: Unit01
    end_height: Unit01
    min_velocity: Measure
    depth: Unit01                          # 1 - vmin / vpeak


class GhostRep(Contract):
    index: int                             # 1-based
    start_s: float
    end_s: float
    eccentric: PhaseSpan | None
    pause: PhaseSpan | None
    concentric: PhaseSpan
    order: Literal["eccentric_first", "concentric_first"]
    outcome: RepOutcome
    outcome_confidence: Unit01
    boundary_sigma_s: float                # 1-sigma of the concentric start, s
    confidence: Unit01
    needs_review: bool = False
    source: Literal["auto", "manual"] = "auto"
    rom: Measure
    mean_velocity: Measure
    peak_velocity: Measure
    concentric_duration: Measure
    eccentric_duration: Measure
    pause_duration: Measure
    drift: Measure                         # max |x - x(start)| during concentric
    sticking: StickingRegion | None = None


# ---------- recordings ----------
class RecordingStatus(StrEnum):
    queued = "queued"
    processing = "processing"
    ready = "ready"
    needs_review = "needs_review"          # usable, but ReviewSpans want a human
    failed = "failed"


class RecordingMeta(Contract):
    lift: Lift
    label: str = Field(max_length=120)
    load_kg: float | None = Field(default=None, ge=0, le=1000)
    recorded_on: str | None = None         # ISO date
    block: str | None = Field(default=None, max_length=80)      # training block
    variation: str | None = Field(default=None, max_length=80)  # technique variation
    is_pr: bool = False
    outcome: RepOutcome | None = None      # user-declared, overrides auto outcome of the LAST rep
    plate_diameter_m: float | None = 0.45  # None = unknown plates -> no metres
    linked_workout_id: str | None = None


class Recording(Contract):
    id: str
    meta: RecordingMeta
    status: RecordingStatus
    progress: Unit01 = 0.0
    error: str | None = None
    is_demo: bool = False
    created_at: datetime
    video: VideoMeta | None = None
    reps: int | None = None
    corrections: Corrections = Corrections()


class RecordingAnalysis(Contract):
    recording: Recording
    track: GhostTrack
    motion: MotionSeries
    reps: list[GhostRep]


# ---------- comparison ----------
class SyncMode(StrEnum):
    real_time = "real_time"                # t0 = concentric start, original physical timing
    position = "position"                  # same fraction of concentric ROM
    phase = "phase"                        # constrained DTW within matching phases
    reference_band = "reference_band"      # subject vs robust band of >= 3 comparable reps


class ComparisonKind(StrEnum):
    vs_pr = "vs_pr"
    success_vs_fail = "success_vs_fail"
    first_vs_last = "first_vs_last"
    same_load = "same_load"
    technique = "technique"
    vs_reference = "vs_reference"


class RepRef(Contract):
    recording_id: str
    rep: int                               # GhostRep.index


class CompareRequest(Contract):
    kind: ComparisonKind
    mode: SyncMode
    subject: RepRef
    references: list[RepRef] = Field(min_length=1, max_length=30)
    grid_size: int = Field(default=101, ge=21, le=401)
    # Reps of one rep's lift only; mirrored = reference filmed from the other side
    mirror_reference: bool | None = None   # None = auto detect, reported back


class TimeMap(Contract):
    """Playback map. For subject raw time s_t[k], show the reference at r_t[k].
    Both strictly raw media time; s_t strictly increasing, r_t non-decreasing.
    Outside the listed range the reference holds its end frame and is flagged ``held``."""
    reference: RepRef
    s_t: list[float]
    r_t: list[float]
    held: list[bool]                       # reference has no matching moment (before start / after end)


class Curve(Contract):
    """A rep sampled on Comparison.axis. t is raw media time at each grid point; v and a are
    looked up from MotionSeries at that raw time (invariant 2). None = not reached / not observed."""
    ref: RepRef
    label: str
    t: list[float | None]
    x: list[float | None]                  # relative to concentric start
    y: list[float | None]                  # relative to concentric start, up
    v: list[float | None]
    a: list[float | None]
    sigma_pos: list[float | None]
    sigma_v: list[float | None]
    sigma_a: list[float | None]


class ChannelName(StrEnum):
    vertical = "vertical"
    horizontal = "horizontal"
    elapsed = "elapsed"
    velocity = "velocity"
    acceleration = "acceleration"


class DivergenceEvent(Contract):
    channel: ChannelName
    k: int                                 # grid index of onset
    axis_value: float
    subject_s: float                       # raw media time, click target
    reference_s: float | None
    height: Unit01 | None                  # fraction of concentric ROM (subject)
    phase: Literal["eccentric", "pause", "concentric"]
    delta: Measure                         # subject - reference at onset
    peak_delta: Measure                    # largest gap inside the sustained run
    sustained_s: float
    onset_sigma_s: float                   # uncertainty of the onset time itself
    confidence: Unit01


class DivergenceChannel(Contract):
    name: ChannelName
    unit: str
    delta: list[float | None]              # subject - reference (or - band median)
    sigma: list[float | None]              # combined 1-sigma, incl. alignment + scale terms
    z: list[float | None]                  # delta / effective sigma (incl. practical floor)
    floor: float                           # smallest difference treated as meaningful
    onset: DivergenceEvent | None


class ReferenceBand(Contract):
    n: int
    used: list[RepRef]
    rejected: list[tuple[RepRef, str]]     # not comparable / outlier, with reason
    x_med: list[float | None]
    x_lo: list[float | None]               # robust ~95 % band (median +- 1.96 * scaled MAD, small-n widened)
    x_hi: list[float | None]
    v_med: list[float | None]
    v_lo: list[float | None]
    v_hi: list[float | None]
    t_med: list[float | None]              # elapsed since concentric start
    t_lo: list[float | None]
    t_hi: list[float | None]


class JointComparison(Contract):
    name: str                              # "knee", "hip", "elbow", "torso", "shoulder"
    subject_deg: list[float | None]
    reference_deg: list[float | None]
    delta_deg: list[float | None]
    sigma_deg: float
    basis: Literal["estimated"] = "estimated"      # 2-D projected angles from a pose model


class DifferenceSummary(Contract):
    """Scalars for the concentric. subject - reference."""
    rom: Measure
    rom_percent: Measure
    duration: Measure
    mean_velocity: Measure
    peak_velocity: Measure
    max_vertical_gap: Measure
    max_horizontal_gap: Measure
    drift: Measure
    peak_acceleration: Measure
    sticking_velocity: Measure
    sticking_height: Measure               # percentage points of ROM


class Comparison(Contract):
    kind: ComparisonKind
    mode: SyncMode
    lift: Lift
    axis: Literal["time_s", "height", "phase"]     # real_time | position, reference_band | phase
    axis_label: str
    grid: list[float]                      # time_s: seconds since concentric start; height 0..1; phase 0..3
    unit: LengthUnit                       # unit of x/y/(v = unit/s) in every curve
    unit_reason: str
    mirrored: bool
    subject: Curve
    references: list[Curve]
    maps: list[TimeMap]                    # one per reference, same order
    band: ReferenceBand | None
    channels: list[DivergenceChannel]
    earliest: DivergenceEvent | None       # earliest sustained onset over all channels
    differences: DifferenceSummary         # vs references[0], or vs band medians
    joints: list[JointComparison]
    headline: str                          # one plain sentence, no overclaiming
    limits: list[str]


class Suggestion(Contract):
    kind: ComparisonKind
    title: str
    why: str
    request: CompareRequest
