"""Plate tracking: detections say where the plate is, optical flow says how it moved.

A detector box is unbiased over time but jitters by a pixel or so, which differentiation turns into velocity noise.
Pyramidal Lucas-Kanade is accurate to a small fraction of a pixel per step but drifts. ``PlateTracker`` runs online,
using a constant-velocity Kalman filter to predict where to look; ``fuse`` then solves for the path that agrees best
with both measurements over the whole clip.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy.linalg import solveh_banded

from .detector import Detection, PlateDetector
from .ingest import Frame

START_SCORE = 0.5            # only a confident detection may start a track
HINT_SCORE = 0.2             # the whole-frame model squashes wide shots; the crop model then has to confirm
KEEP_SCORE = 0.3             # near a predicted position a weaker one is credible
CHECK_EVERY = 3              # frames between detector checks while optical flow holds
FIND_EVERY = 5               # frames between whole-frame searches while the plate is lost
MAX_RADIUS_CHANGE = 0.18     # the camera does not move, so another size means another plate
GATE_RADII = 0.6             # a check must land this close to the prediction, in plate radii
MAX_BAR_SPEED = 25.0         # plate radii per second (about 5.6 m/s): bounds where a lost plate can reappear
EDGE_PX = 1.5
FLOW_POINTS = 60
MIN_FLOW_POINTS = 8
MAX_FLOW_ROUND_TRIP_PX = 0.6 # forward-backward disagreement above this means the point was not followed
MIN_FLOW_INLIERS = 0.5
FLOW_WINDOW = (21, 21)
# Measured on a clean rendered clip: 0.3 px box jitter on a 90 px plate and 0.04 px flow error per step. Both are set
# about three times wider because real footage is worse; their ratio is what shapes the path.
DETECTION_SIGMA_RADII = 0.012
FLOW_SIGMA_PX = 0.12
ACCELERATION_SIGMA_RADII = 40.0  # radii per second squared, about 9 m/s2: a dropped bar is still inside the gate


@dataclass
class Observation:
    t: float
    prediction: tuple[float, float] | None = None
    detection: Detection | None = None
    flow: tuple[float, float] | None = None     # displacement of the plate centre since the previous frame
    support: float = 0.0                        # share of flow points that moved with the plate


class KalmanPoint:
    """Constant-velocity filter on the plate centre. State: x, y, vx, vy."""

    def __init__(self, x: float, y: float, radius: float) -> None:
        self.radius = radius
        self.state = np.array([x, y, 0.0, 0.0])
        sigma = DETECTION_SIGMA_RADII * radius
        self.cov = np.diag([sigma**2, sigma**2, (5 * radius) ** 2, (5 * radius) ** 2])

    def predict(self, dt: float) -> None:
        f = np.eye(4)
        f[0, 2] = f[1, 3] = dt
        g = np.array([[dt * dt / 2, 0], [0, dt * dt / 2], [dt, 0], [0, dt]])
        self.state = f @ self.state
        self.cov = f @ self.cov @ f.T + g @ g.T * (ACCELERATION_SIGMA_RADII * self.radius) ** 2

    def update(self, x: float, y: float, sigma: float) -> None:
        h = np.eye(2, 4)
        gain = self.cov @ h.T @ np.linalg.inv(h @ self.cov @ h.T + np.eye(2) * sigma**2)
        self.state = self.state + gain @ (np.array([x, y]) - self.state[:2])
        self.cov = (np.eye(4) - gain @ h) @ self.cov

    @property
    def position(self) -> tuple[float, float]:
        return float(self.state[0]), float(self.state[1])


@dataclass
class PlateTracker:
    detector: PlateDetector
    seed: Detection | None = None               # working pixels; restricts which plate may start the track
    observations: list[Observation] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._filter: KalmanPoint | None = None
        self._radius: float | None = None
        self._previous: np.ndarray | None = None
        self._last_t = 0.0
        self._confirmed_t = 0.0
        self._confirmed_at: tuple[float, float] = (0.0, 0.0)
        self._since_check = 0
        self._failed_checks = 0
        self._locked = False
        self._frame = -1

    def step(self, frame: Frame) -> Observation:
        self._frame += 1
        grey = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
        now = Observation(frame.t)
        self.observations.append(now)
        if self._locked:
            self._follow(frame, grey, now)
        elif self._frame % FIND_EVERY == 0:
            self._search(frame, now)
        self._previous, self._last_t = grey, frame.t
        return now

    def _follow(self, frame: Frame, grey: np.ndarray, now: Observation) -> None:
        before = self._filter.position
        self._filter.predict(frame.t - self._last_t)
        moved = _plate_flow(self._previous, grey, before, self._filter.position, self._radius)
        if moved is not None:
            now.flow, now.support = moved
            self._filter.update(before[0] + now.flow[0], before[1] + now.flow[1], 1.0)
        now.prediction = self._filter.position
        self._since_check += 1
        if moved is not None and self._since_check < CHECK_EVERY and not self._failed_checks:
            return
        self._since_check = 0
        found = self._check(frame.image)
        if found is not None:
            self._accept(found, now)
            return
        self._failed_checks += 1
        if self._failed_checks >= 2:            # one miss can be a blurred frame, two in a row is not
            self._locked = False

    def _check(self, image: np.ndarray) -> Detection | None:
        x, y = self._filter.position
        for d in self.detector.near(image, x, y, self._radius, KEEP_SCORE):
            if np.hypot(d.x - x, d.y - y) < GATE_RADII * self._radius and self._same_size(d) \
                    and _whole(d, image):
                return d
        return None

    def _search(self, frame: Frame, now: Observation) -> None:
        for d in self.detector.find(frame.image, HINT_SCORE):
            if self._radius is None:
                if self.seed is not None and np.hypot(d.x - self.seed.x, d.y - self.seed.y) > self.seed.radius:
                    continue
            else:
                reach = (1.0 + MAX_BAR_SPEED * (frame.t - self._confirmed_t)) * self._radius
                if not self._same_size(d) or np.hypot(d.x - self._confirmed_at[0],
                                                      d.y - self._confirmed_at[1]) > reach:
                    continue
            # The crop model localises better than the whole-frame one, which squashes the picture to a square.
            refined = self.detector.near(frame.image, d.x, d.y, d.radius, START_SCORE)
            if (not refined or not _whole(refined[0], frame.image)
                    or np.hypot(refined[0].x - d.x, refined[0].y - d.y) > GATE_RADII * d.radius):
                continue
            self._radius = self._radius or refined[0].radius
            self._filter = KalmanPoint(refined[0].x, refined[0].y, self._radius)
            self._accept(refined[0], now)
            self._locked = True
            return

    def _same_size(self, d: Detection) -> bool:
        return abs(d.radius / self._radius - 1) < MAX_RADIUS_CHANGE

    def _accept(self, d: Detection, now: Observation) -> None:
        now.detection = d
        self._filter.update(d.x, d.y, DETECTION_SIGMA_RADII * self._radius)
        self._confirmed_t, self._confirmed_at = now.t, (d.x, d.y)
        self._failed_checks = self._since_check = 0


def _whole(d: Detection, image: np.ndarray) -> bool:
    """A plate cut off by the edge of the picture has a box whose middle is not the plate centre."""
    height, width = image.shape[:2]
    return (d.x - d.width / 2 > EDGE_PX and d.y - d.height / 2 > EDGE_PX
            and d.x + d.width / 2 < width - EDGE_PX and d.y + d.height / 2 < height - EDGE_PX)


def _plate_flow(before: np.ndarray, after: np.ndarray, centre: tuple[float, float], guess: tuple[float, float],
                radius: float) -> tuple[tuple[float, float], float] | None:
    """Displacement of the plate centre between two frames, or None when too little of the plate can be followed."""
    pad = int(radius * 1.6) + 30
    x0, y0 = (max(0, int(c) - pad) for c in centre)
    window = (slice(y0, int(centre[1]) + pad), slice(x0, int(centre[0]) + pad))
    a, b = before[window], after[window]
    if min(a.shape) < 32:
        return None
    local = np.array(centre) - [x0, y0]
    mask = np.zeros_like(a)
    cv2.circle(mask, (round(local[0]), round(local[1])), max(4, int(radius * 0.92)), 255, -1)
    points = cv2.goodFeaturesToTrack(a, FLOW_POINTS, 0.01, max(3.0, radius * 0.08), mask=mask)
    if points is None or len(points) < MIN_FLOW_POINTS:
        return None
    points = points.astype(np.float32)
    start = points + np.float32([guess[0] - centre[0], guess[1] - centre[1]])
    options = dict(winSize=FLOW_WINDOW, maxLevel=3, flags=cv2.OPTFLOW_USE_INITIAL_FLOW,
                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.005))
    there, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, points, start, **options)
    back, ok_back, _ = cv2.calcOpticalFlowPyrLK(b, a, there, points.copy(), **options)
    good = (ok.ravel() == 1) & (ok_back.ravel() == 1)
    good &= np.linalg.norm((back - points).reshape(-1, 2), axis=1) < MAX_FLOW_ROUND_TRIP_PX
    if good.sum() < MIN_FLOW_POINTS:
        return None
    src, dst = points.reshape(-1, 2)[good], there.reshape(-1, 2)[good]
    # A similarity transform lets the plate spin on the sleeve without that being read as movement of its centre.
    matrix, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=1.0)
    if matrix is None or inliers.sum() < max(MIN_FLOW_POINTS, MIN_FLOW_INLIERS * len(src)):
        return None
    moved = matrix[:, :2] @ local + matrix[:, 2] - local
    return (float(moved[0]), float(moved[1])), float(inliers.sum() / len(points))


def seen_mask(observations: list[Observation]) -> np.ndarray:
    """Frames where the plate was really observed.

    Between two detections optical flow must connect every frame. Flow that runs on after the last detection is not
    trusted: it may be following whatever moved in front of the plate.
    """
    seen = np.array([o.detection is not None for o in observations])
    anchors = np.flatnonzero(seen)
    for a, b in zip(anchors[:-1], anchors[1:], strict=True):
        if all(o.flow is not None for o in observations[a + 1:b + 1]):
            seen[a:b + 1] = True
    return seen


def fuse(observations: list[Observation], seen: np.ndarray, radius: float) -> np.ndarray:
    """Least-squares centre per frame, NaN where not seen. The batch form of a Kalman smoother with flow as control."""
    out = np.full((len(observations), 2), np.nan)
    sigma = DETECTION_SIGMA_RADII * radius
    edges = np.flatnonzero(np.diff(np.concatenate([[False], seen, [False]]).astype(int)))
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        run = observations[a:b]
        for axis in range(2):
            anchor = np.array([np.nan if o.detection is None else (o.detection.x, o.detection.y)[axis] for o in run])
            step = np.array([np.nan if o.flow is None else o.flow[axis] for o in run])
            out[a:b, axis] = _solve(anchor, step, sigma)
    return out


def _solve(anchor: np.ndarray, step: np.ndarray, sigma: float) -> np.ndarray:
    has_anchor, has_step = np.isfinite(anchor), np.isfinite(step)
    has_step[0] = False
    linked = np.where(has_step, 1 / FLOW_SIGMA_PX**2, 0.0)
    weight = np.where(has_anchor, 1 / sigma**2, 0.0)
    target = np.nan_to_num(anchor)
    delta = np.where(has_step, np.nan_to_num(step), 0.0)
    position = target
    for _ in range(4):
        diagonal = weight + linked + np.append(linked[1:], 0)
        right = weight * target + linked * delta - np.append((linked * delta)[1:], 0)
        upper = np.concatenate([[0.0], -linked[1:]])
        position = solveh_banded(np.vstack([upper, diagonal]), right)
        residual = np.abs(position - target) / sigma
        # Huber weights: a box thrown off by a hand or a logo should not bend the path.
        weight = np.where(has_anchor, np.minimum(1.0, 1.5 / np.maximum(residual, 1e-6)) / sigma**2, 0.0)
    return position
