"""Bar motion on the raw clock: scale policy, smoothing, rep segmentation and adapters."""
from second_attempt.ghost.motion.segment import segment
from second_attempt.ghost.motion.series import (
    MAX_GAP_S,
    build_motion,
    build_scale,
    calibration_sufficient,
    gaps,
    sample,
    track_from_shared,
    track_to_shared,
)

__all__ = ["MAX_GAP_S", "build_motion", "build_scale", "calibration_sufficient", "gaps", "sample", "segment",
           "track_from_shared", "track_to_shared"]
