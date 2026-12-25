"""The tracker against motion we painted ourselves, with a stand-in detector whose errors we control."""
import cv2
import numpy as np
import pytest

from second_attempt.vision.bar import Observation, PlateTracker, fuse, seen_mask
from second_attempt.vision.detector import Detection
from second_attempt.vision.ingest import Frame

RADIUS = 60.0


def _plate_image(x: float, y: float, covered: bool = False) -> np.ndarray:
    rng = np.random.default_rng(3)
    size = 2 * int(RADIUS) + 21
    texture = cv2.GaussianBlur(rng.uniform(20, 235, (size, size)).astype(np.float32), (0, 0), 2.0)
    disc = np.zeros((size, size), np.float32)
    cv2.circle(disc, (size // 2, size // 2), int(RADIUS), 1.0, -1)
    move = np.float32([[1, 0, x - size // 2], [0, 1, y - size // 2]])
    plate, alpha = (cv2.warpAffine(v, move, (480, 640)) for v in (texture, disc))
    image = 90 * (1 - alpha) + plate * alpha
    if covered:
        image[:, int(x - 80):int(x + 80)] = 40
    return cv2.cvtColor(image.astype(np.uint8), cv2.COLOR_GRAY2BGR)


class ScriptedDetector:
    """Returns the true centre plus box jitter, or nothing while the plate is covered."""

    def __init__(self, jitter: float = 1.0) -> None:
        self.rng = np.random.default_rng(5)
        self.jitter = jitter
        self.truth: tuple[float, float] | None = None

    def find(self, image, min_score):
        if self.truth is None:
            return []
        x, y = np.array(self.truth) + self.rng.normal(0, self.jitter, 2)
        return [Detection(x, y, 2 * RADIUS, 2 * RADIUS, 0.9)]

    def near(self, image, x, y, radius, min_score):
        return self.find(image, min_score)


def _track(path: np.ndarray, hidden: range = range(0)) -> tuple[np.ndarray, np.ndarray]:
    detector = ScriptedDetector()
    tracker = PlateTracker(detector)
    for k, (x, y) in enumerate(path):
        detector.truth = None if k in hidden else (x, y)
        tracker.step(Frame(k, k / 30, _plate_image(x, y, covered=k in hidden), 1.0))
    seen = seen_mask(tracker.observations)
    return fuse(tracker.observations, seen, RADIUS), seen


@pytest.fixture(scope="module")
def path() -> np.ndarray:
    t = np.arange(60) / 30
    return np.column_stack([240 + 6 * np.sin(2 * t), 320 + 120 * np.sin(np.pi * t)])


def test_fused_path_is_smoother_than_the_detector(path):
    centre, seen = _track(path)
    assert seen[:-3].all()
    error = (centre - path)[seen]
    assert np.abs(error.mean(0)).max() < 0.6
    # Velocity error per step in px; the detector alone would give sqrt(2) px.
    assert np.std(np.diff(error, axis=0)) < 0.2


def test_covered_plate_is_reported_as_not_seen(path):
    hidden = range(25, 40)
    centre, seen = _track(path, hidden)
    assert not seen[list(hidden)].any()
    assert np.isnan(centre[list(hidden)]).all()
    assert seen[46:57].all()
    assert np.abs(centre[46:57] - path[46:57]).max() < 2.5


def test_flow_without_a_later_detection_is_not_trusted():
    box = Detection(100, 100, 120, 120, 0.9)
    observations = [Observation(0.0, detection=box), *(Observation(t, flow=(1.0, 0.0)) for t in (0.1, 0.2))]
    assert seen_mask(observations).tolist() == [True, False, False]


def test_nothing_in_the_picture_gives_no_track():
    tracker = PlateTracker(ScriptedDetector())
    for k in range(12):
        tracker.step(Frame(k, k / 30, np.full((640, 480, 3), 90, np.uint8), 1.0))
    assert not seen_mask(tracker.observations).any()


def test_plate_cut_off_by_the_frame_edge_is_not_measured():
    t = np.arange(30) / 30
    path = np.column_stack([np.full(30, 240.0), 200 - 260 * t])
    _, seen = _track(path)
    cut_off = path[:, 1] < RADIUS - 5
    assert seen[:10].all() and cut_off.any()
    assert not seen[cut_off].any()
