"""Synthetic, clearly labelled demo clips. Only the VIDEO is synthetic: it is rendered, then goes through the
same ingest, tracking and segmentation as an upload. Nothing here writes a result."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import RecordingMeta

PREFIX = "Demo · "


@dataclass(frozen=True)
class DemoClip:
    key: str
    meta: RecordingMeta
    reps: list[dict]  # make_rep keyword arguments
    slower: list[float]
    seed: int = 0
    rep_seed: int | None = None


def _meta(label: str, load: float, day: str, block: str, variation: str | None = None, pr: bool = False):
    return RecordingMeta(
        lift=Lift.squat,
        label=PREFIX + label,
        load_kg=load,
        recorded_on=day,
        block=block,
        variation=variation,
        is_pr=pr,
    )


# Every rep starts from the same drive, so differences begin where they were put: around 38 % of the way up.
_DRIVE = dict(sticking_depth=0.4, con_s=1.5, pause_s=0.25, drift_m=0.03)
_ONSET_HEIGHT = 0.38


def _slows(by_mps: float) -> dict:
    from second_attempt.ghost.synth.trajectories import Onset

    return dict(onset=Onset(height=_ONSET_HEIGHT, channel="velocity", magnitude=-by_mps))


# Listed oldest first, so the missed attempt ends up on top of the list. ``slower`` holds, per rep, how much
# speed (m/s) is lost from the onset on.
CLIPS = [
    DemoClip(
        "pr",
        _meta("Squat 180 kg, PR", 180, "2026-02-14", "Strength block", pr=True),
        [dict(ecc_s=1.2)],
        slower=[0.10],
        seed=1,
    ),
    DemoClip(
        "five",
        _meta("Squat 165 kg x 5", 165, "2026-03-02", "Volume block"),
        [dict(ecc_s=e) for e in (0.9, 0.9, 0.95, 0.95, 1.0)],
        slower=[0, 0.02, 0.05, 0.09, 0.14],
        seed=2,
    ),
    DemoClip(
        "paused",
        _meta("Paused squat 165 kg", 165, "2026-03-09", "Volume block", "paused"),
        [dict(ecc_s=1.3, pause_s=1.2, drift_m=0.015)],
        slower=[0.04],
        seed=3,
    ),
    DemoClip(
        "single",
        _meta("Squat 177.5 kg", 177.5, "2026-04-04", "Peaking block"),
        [dict(ecc_s=1.15)],
        slower=[0.06],
        seed=4,
    ),
    # make_rep draws the stall height from its seed; this one leaves the common curve at 38 % too
    DemoClip(
        "miss",
        _meta("Squat 180 kg, missed", 180, "2026-04-18", "Peaking block"),
        [dict(ecc_s=1.25, fail=True)],
        slower=[0],
        seed=5,
        rep_seed=9,
    ),
]
BY_KEY = {c.key: c for c in CLIPS}


def synth_reps(clip: DemoClip) -> list:
    from second_attempt.ghost.synth.trajectories import make_rep

    first = clip.seed * 100 if clip.rep_seed is None else clip.rep_seed
    return [
        make_rep(clip.meta.lift, seed=first + i, **{**_DRIVE, **kw, **(_slows(slow) if slow else {})})
        for i, (kw, slow) in enumerate(zip(clip.reps, clip.slower, strict=True))
    ]


def render(key: str, path: Path) -> None:
    from second_attempt.ghost.synth.render import render_video

    clip = BY_KEY[key]
    render_video(synth_reps(clip), path, size=(720, 1280), fps=30, seed=clip.seed)
