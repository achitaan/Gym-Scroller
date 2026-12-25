"""Small analytic bar-path generator. Truth is integrated at 1 kHz and known exactly."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from second_attempt.contracts import Calibration, VideoMeta
from second_attempt.ghost.contracts import (
    CameraReport,
    GhostFrame,
    GhostTrack,
    PerspectiveReport,
    TrackState,
)

# Speed profiles from abrupt to gentle starts. Only the shape matters: move() rescales to the distance.
SHAPES = {
    "abrupt": lambda u: u**0.75 * (1 - u) ** 0.75,
    "sine": lambda u: np.sin(np.pi * u),
    "minjerk": lambda u: u**2 * (1 - u) ** 2,
    "grind": lambda u: u**1.5 * (1 - u) ** 0.8,
}


@dataclass
class Path:
    """Vertical velocity built move by move; ``marks`` holds true (kind, start, end)."""
    hz: int = 1000
    v: list = field(default_factory=list)
    marks: list = field(default_factory=list)

    @property
    def now(self) -> float:
        return sum(len(a) for a in self.v) / self.hz

    def rest(self, s, kind="rest"):
        self.marks.append((kind, self.now, self.now + s))
        self.v.append(np.zeros(int(round(s * self.hz))))
        return self

    def move(self, d, s, kind="move", dip=0.0, at=0.45, width=0.09, shape="minjerk"):
        n = int(round(s * self.hz))
        u = np.linspace(0, 1, n, endpoint=False)
        w = SHAPES[shape](u)
        w = w * (1 - dip * np.exp(-0.5 * ((u - at) / width) ** 2))
        self.marks.append((kind, self.now, self.now + n / self.hz))
        self.v.append(d * w / (w.sum() / self.hz))
        return self

    def build(self):
        v = np.concatenate(self.v)
        t = np.arange(len(v)) / self.hz
        y = np.concatenate([[0], np.cumsum(0.5 * (v[1:] + v[:-1])) / self.hz])
        return t, y, v, np.gradient(v, t)

    def spans(self, kind):
        return [(a, b) for k, a, b in self.marks if k == kind]


def track_of(path: Path, *, fps=30.0, ppm=300.0, noise=0.5, seed=0, gaps=(), vfr=False, sigma_rel=0.015,
             calibrated=True, plate=True, t0=0.0, dropout=0.0, drift=0.02, claimed=None):
    t1, y1, _, _ = path.build()
    rng = np.random.default_rng(seed)
    n = int(t1[-1] * fps)
    t = np.arange(n) / fps
    if vfr:
        t = t + rng.uniform(-0.3, 0.3, n) / fps
        t -= t[0]
    y = np.interp(t, t1, y1)
    x = drift * np.sin(2 * np.pi * t / max(t1[-1], 1))
    frames = []
    for i in range(n):
        hidden = any(a <= t[i] <= b for a, b in gaps) or rng.random() < dropout
        ex, ey = rng.normal(0, noise, 2)
        px, py = 400 + x[i] * ppm + ex, 900 - y[i] * ppm + ey
        if hidden:
            # A wrong position on purpose: the motion code must not read it.
            frames.append(GhostFrame(i=i, t=t0 + t[i], x=px + 60, y=py + 60, cx=px + 60, cy=py + 60,
                                     sigma_px=30, state=TrackState.predicted))
            continue
        r = 0.225 * ppm if plate else None
        frames.append(GhostFrame(i=i, t=t0 + t[i], x=px, y=py, cx=px, cy=py, sx=r, sy=r,
                                 sigma_px=claimed or max(noise, 0.1), score=0.9, state=TrackState.detected))
    cal = (Calibration(method="plate_diameter", metres_per_pixel=1 / ppm, sigma_rel=sigma_rel)
           if calibrated else Calibration(method="none"))
    seen = sum(f.state == TrackState.detected for f in frames)
    return GhostTrack(
        video=VideoMeta(width=1080, height=1920, fps=fps, duration_s=float(t[-1]), analysed_fps=fps),
        calibration=cal, camera=CameraReport(compensated=False, max_shift_px=0, residual_px=0),
        perspective=PerspectiveReport(corrected=False, method="none"), frames=frames,
        coverage=seen / n, bar_model="synthetic")


def squat(reps=1, rom=0.55, ecc=1.5, pause=0.4, con=1.4, dip=0.45, fail=None, unrack=True, rest=0.8,
          fatigue=0.0, tail=1.0, shape="minjerk"):
    """``fail`` = height fraction at which the last rep reverses."""
    p = Path()
    if unrack:
        p.rest(0.7).move(0.06, 0.5).rest(0.4).move(-0.03, 0.6).rest(0.8)
    else:
        p.rest(0.8)
    for k in range(reps):
        p.move(-rom, ecc, "ecc", shape=shape).rest(pause, "pause")
        if fail is not None and k == reps - 1:
            p.move(rom * fail, con, "con").rest(0.15).move(-rom * fail, 0.8, "drop").rest(tail)
        else:
            p.move(rom, con * (1 + fatigue * k), "con", dip=dip, shape=shape).rest(rest)
    if fail is None and unrack:
        p.move(-0.05, 0.4).rest(0.5)
    return p


def deadlift(reps=1, rom=0.55, con=1.5, dip=0.4, hold=0.6, lower=1.2, floor=0.5, fail=None, dropped=False,
             shape="minjerk"):
    p = Path().rest(1.0)
    for k in range(reps):
        if fail is not None and k == reps - 1:
            p.move(rom * fail, con, "con").rest(0.1).move(-rom * fail, 0.6, "ecc").rest(1.0)
            continue
        p.move(rom, con, "con", dip=dip, shape=shape).rest(hold)
        if dropped:
            tf = np.sqrt(2 * rom / 9.81)
            n = int(tf * p.hz)
            p.marks.append(("drop", p.now, p.now + n / p.hz))
            fall = -9.81 * np.arange(n) / p.hz
            p.v.append(fall * rom / (-fall.sum() / p.hz))
            p.move(0.06, 0.2).move(-0.06, 0.2).rest(1.0)
        else:
            p.move(-rom, lower, "ecc").rest(floor)
    return p


