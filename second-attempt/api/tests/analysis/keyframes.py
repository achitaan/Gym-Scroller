"""A second, independent motion generator.

``simulate.py`` shapes every phase from sines on a fixed script. Here a set is a list of free-form legs: velocity
keyframes joined by a monotone cubic and scaled so that each leg covers exactly the stated distance. Nothing is shared
with ``simulate.py``, so a mistake in one of them cannot hide a mistake in the analysis.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.interpolate import PchipInterpolator

from second_attempt.contracts import BarSample, Calibration, Lift, TrackedFrame, TrackedSet, VideoMeta

CLOCK_HZ = 2000
SMOOTH = ((0, 0), (0.25, 0.8), (0.5, 1), (0.75, 0.8), (1, 0))
GRIND = ((0, 0), (0.15, 1), (0.45, 0.3), (0.75, 0.9), (1, 0))
TWO_DIPS = ((0, 0), (0.10, 1), (0.30, 0.25), (0.48, 0.8), (0.68, 0.2), (0.86, 0.7), (1, 0))
DROP = ((0, 0), (0.85, 1), (1, 0))


@dataclass
class Leg:
    start: float
    end: float
    dy: float
    mean: float
    peak: float
    slowest_pct: float | None     # height of the first interior speed minimum, % of the leg


@dataclass
class Motion:
    height: float = 0.0
    v: list[np.ndarray] = field(default_factory=list)
    x: list[np.ndarray] = field(default_factory=list)
    legs: list[Leg] = field(default_factory=list)
    now: float = 0.0

    def leg(self, dy: float, seconds: float, keys=SMOOTH, bulge: float = 0.0, shift: float = 0.0) -> Leg:
        n = round(seconds * CLOCK_HZ)
        u = (np.arange(n) + 0.5) / n
        speed = PchipInterpolator(*zip(*keys, strict=True))(u)
        speed = speed / speed.mean()
        climbed = np.cumsum(speed) / n
        inner = np.flatnonzero((speed[1:-1] < speed[:-2]) & (speed[1:-1] <= speed[2:])) + 1
        mean = abs(dy) / seconds
        x0 = self.x[-1][-1] if self.x else 0.0
        self.v.append(speed * dy / seconds)
        self.x.append(x0 + shift * climbed + bulge * np.sin(np.pi * climbed))
        out = Leg(self.now, self.now + n / CLOCK_HZ, dy, mean, mean * float(speed.max()),
                  float(100 * climbed[inner[0]]) if inner.size else None)
        self.now = out.end
        self.legs.append(out)
        return out

    def hold(self, seconds: float) -> None:
        n = round(seconds * CLOCK_HZ)
        if n == 0:
            return
        self.v.append(np.zeros(n))
        self.x.append(np.full(n, self.x[-1][-1] if self.x else 0.0))
        self.now += n / CLOCK_HZ

    def film(self, lift: Lift | str, fps: float = 30.0, *, times=None, noise_px: float = 0.8, seed: int = 0,
             metres_per_pixel: float = 0.0025, size=(1080, 1920), begin: float = 0.0, stop: float | None = None,
             calibrated: bool = True) -> TrackedSet:
        rng = np.random.default_rng(seed)
        v, x = np.concatenate(self.v), np.concatenate(self.x)
        clock = np.arange(1, v.size + 1) / CLOCK_HZ
        y = self.height + np.cumsum(v) / CLOCK_HZ
        stop = min(stop or self.now, self.now)
        t = np.arange(begin, stop, 1 / fps) if times is None else np.asarray(times, dtype=float)
        px = size[0] / 2 + np.interp(t, clock, x) / metres_per_pixel + rng.normal(0, noise_px, t.size)
        py = 0.8 * size[1] - np.interp(t, clock, y) / metres_per_pixel + rng.normal(0, noise_px, t.size)
        radius = 0.225 / metres_per_pixel
        frames = [TrackedFrame(t=float(a), bar=BarSample(x=float(b), y=float(c), radius=radius, score=0.9))
                  for a, b, c in zip(t, px, py, strict=True)]
        scale = (Calibration(method="plate_diameter", metres_per_pixel=metres_per_pixel, sigma_rel=0.02)
                 if calibrated else Calibration(method="none"))
        return TrackedSet(lift=Lift(lift), calibration=scale, frames=frames, runtime="keyframes",
                          video=VideoMeta(width=size[0], height=size[1], fps=fps, duration_s=float(t[-1] - t[0]),
                                          analysed_fps=fps))
