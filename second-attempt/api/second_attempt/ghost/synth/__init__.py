"""Synthetic lifts with exact ground truth, for tests, evaluation and labelled demo clips."""

from second_attempt.ghost.synth.trajectories import (
    Onset,
    SynthRep,
    SynthTruth,
    TruthRep,
    lifter_joints,
    make_rep,
    make_track,
)

__all__ = [
    "Onset",
    "SynthRep",
    "SynthTruth",
    "TruthRep",
    "lifter_joints",
    "make_rep",
    "make_track",
    "render_video",
]


def __getattr__(name: str):
    if name == "render_video":  # cv2 only when rendering
        from second_attempt.ghost.synth.render import render_video

        return render_video
    raise AttributeError(name)
