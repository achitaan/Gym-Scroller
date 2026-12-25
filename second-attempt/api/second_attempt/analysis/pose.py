"""Pose landmarks as a function of time.

Pose runs slower than the bar tracker (about 10 Hz in the browser), so posed frames are samples on a clock. Whether
a moment is usable depends on how near the posed frames around it are, never on the share of frames with a pose.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from second_attempt.contracts import TrackedSet

POSE_BRIDGE_S = 0.3         # joints are interpolated between posed frames at most this far apart
FIT_HALF_WINDOW_S = 0.25    # five posed frames at 10 Hz: enough for a parabola through the bottom of a rep
JOINTS = 33


@dataclass
class PoseTrack:
    start: float             # of the clip
    end: float
    t: np.ndarray
    image: np.ndarray        # posed frames x 33 x (x, y up, score), pixels
    world: np.ndarray | None  # posed frames x 33 x (x, y up, z toward camera), metres; NaN where absent

    @property
    def views(self) -> list[np.ndarray]:
        """Indices of posed frames, split wherever two of them are too far apart to interpolate."""
        return np.split(np.arange(self.t.size), np.flatnonzero(np.diff(self.t) > POSE_BRIDGE_S + 1e-6) + 1)

    @property
    def coverage(self) -> float:
        """Share of the clip's time in which the body is known."""
        length = self.end - self.start
        gaps = np.diff(np.concatenate([[self.start], self.t, [self.end]]))
        return float(gaps[gaps <= POSE_BRIDGE_S + 1e-6].sum() / length) if length > 0 else 0.0

    def covers(self, when: float) -> bool:
        before, after = self.t[self.t <= when], self.t[self.t >= when]
        left = before[-1] if before.size else self.start
        right = after[0] if after.size else self.end
        return bool(right - left <= POSE_BRIDGE_S + 1e-6 and (before.size or after.size))

    def near(self, when: float) -> np.ndarray:
        """Indices of the posed frames used for a local fit, never from beyond a gap."""
        for view in self.views:
            if view.size and self.t[view[0]] - POSE_BRIDGE_S <= when <= self.t[view[-1]] + POSE_BRIDGE_S:
                close = view[np.abs(self.t[view] - when) <= FIT_HALF_WINDOW_S + 1e-6]
                if close.size:
                    return close
        return np.zeros(0, dtype=int)


def pose_track(tracked: TrackedSet) -> PoseTrack | None:
    frames = [f for f in tracked.frames if f.pose and len(f.pose) == JOINTS]
    if not frames:
        return None
    clock = np.array([f.t for f in frames])           # a repeated or backward timestamp is the same moment again
    keep = np.concatenate([[True], clock[1:] > np.maximum.accumulate(clock)[:-1]])
    frames = [f for f, new in zip(frames, keep, strict=True) if new]
    image = np.array([[(p.x, -p.y, p.score) for p in f.pose] for f in frames], dtype=float)
    blank = np.full((JOINTS, 3), np.nan)
    world = None
    if any(f.world for f in frames):
        world = np.array([[(p.x, -p.y, -p.z) for p in f.world]
                          if f.world and len(f.world) == JOINTS else blank for f in frames], dtype=float)
    return PoseTrack(tracked.frames[0].t, tracked.frames[-1].t, np.array([f.t for f in frames]), image, world)


def value_at(t: np.ndarray, values: np.ndarray, when: float) -> tuple[float, float]:
    """Least-squares parabola (a line below five samples) evaluated at ``when``, with its 1-sigma."""
    design = np.vander(t - when, 3 if t.size >= 5 else 2, increasing=True)
    solution, *_ = np.linalg.lstsq(design, values, rcond=None)
    spare = t.size - design.shape[1]
    scatter = float(np.sqrt(np.sum((values - design @ solution) ** 2) / spare))
    return float(solution[0]), scatter * float(np.sqrt(np.linalg.pinv(design.T @ design)[0, 0]))
