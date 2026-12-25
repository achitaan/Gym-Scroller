"""Tracked bar samples -> uniform, up-positive trajectory with propagated uncertainty."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from second_attempt.analysis.signal import MAX_BRIDGE_S, local_cubic, outliers, runs, sample_noise
from second_attempt.contracts import TrackedSet, Trajectory

MIN_SCORE = 0.2             # below this the tracker itself says it is guessing
MIN_SAMPLES = 8             # under a third of a second at 30 fps nothing can be differentiated
MAX_GRID_HZ = 60.0          # bar motion has no content above ~10 Hz
UNKNOWN_SIGMA_PX = 1e4      # attached to velocity inside unbridged gaps: "we do not know"
DEFAULT_SIGMA_REL = 0.05    # a scale that arrives without an error estimate is treated as rough
UNKNOWN_SIGMA_MPS = 10.0    # the same statement in m/s, faster than any barbell


@dataclass
class BarFit:
    """Everything in pixels, up positive. ``seen`` is False where the bar was interpolated."""
    t: np.ndarray
    x: np.ndarray
    y: np.ndarray
    v: np.ndarray
    a: np.ndarray
    v_sigma: np.ndarray
    x_sigma: np.ndarray
    y_sigma: np.ndarray
    seen: np.ndarray


def fit_bar(tracked: TrackedSet) -> BarFit | None:
    raw = np.array([(f.t, f.bar.x, -f.bar.y) for f in tracked.frames
                    if f.bar.x is not None and f.bar.y is not None and f.bar.score >= MIN_SCORE], dtype=float)
    if raw.shape[0] < MIN_SAMPLES:
        return None
    raw = raw[np.concatenate([[True], np.diff(np.maximum.accumulate(raw[:, 0])) > 1e-6])]
    raw = raw[~(outliers(raw[:, 1]) | outliers(raw[:, 2]))]
    if raw.shape[0] < MIN_SAMPLES:
        return None
    t, xy = raw[:, 0], raw[:, 1:]
    dt = max(float(np.median(np.diff(t))), 1 / MAX_GRID_HZ)
    grid = t[0] + dt * np.arange(int((t[-1] - t[0]) / dt + 1e-6) + 1)
    noise_x, noise_y = sample_noise(t, xy[:, 0]), sample_noise(t, xy[:, 1])

    right = np.clip(np.searchsorted(t, grid), 0, t.size - 1)
    left = np.maximum(right - 1, 0)
    seen = np.minimum(np.abs(t[right] - grid), np.abs(t[left] - grid)) <= 0.75 * dt
    position = np.stack([np.interp(grid, t, xy[:, c]) for c in (0, 1)], axis=1)
    v, a = np.gradient(position[:, 1], dt) if grid.size > 1 else np.zeros(1), np.zeros(grid.size)
    v_sigma = np.full(grid.size, UNKNOWN_SIGMA_PX)
    x_sigma, y_sigma = np.full(grid.size, UNKNOWN_SIGMA_PX), np.full(grid.size, UNKNOWN_SIGMA_PX)

    breaks = np.flatnonzero(np.diff(t) > MAX_BRIDGE_S) + 1
    for part in np.split(np.arange(t.size), breaks):
        if part.size < MIN_SAMPLES:
            continue
        inside = (grid >= t[part[0]] - 1e-9) & (grid <= t[part[-1]] + 1e-9)
        if not inside.any():
            continue
        fit = local_cubic(t[part], xy[part], grid[inside])
        position[inside] = fit.value
        v[inside], a[inside] = fit.velocity[:, 1], fit.acceleration[:, 1]
        v_sigma[inside] = noise_y * fit.velocity_gain
        x_sigma[inside], y_sigma[inside] = noise_x * fit.value_gain, noise_y * fit.value_gain
    return BarFit(grid, position[:, 0], position[:, 1], v, a, v_sigma, x_sigma, y_sigma, seen)


def scale_of(tracked: TrackedSet) -> tuple[float, float] | None:
    """(metres per pixel, relative 1-sigma) or None when the clip has no usable scale."""
    c = tracked.calibration
    if c.method == "none" or not c.metres_per_pixel or c.metres_per_pixel <= 0:
        return None
    return c.metres_per_pixel, c.sigma_rel if c.sigma_rel is not None else DEFAULT_SIGMA_REL


def build_trajectory(tracked: TrackedSet) -> Trajectory:
    fit, scale = fit_bar(tracked), scale_of(tracked)
    empty = [] if scale else None
    if fit is None:
        return Trajectory(t=[], x_m=empty, y_m=empty, v_mps=empty, v_sigma_mps=empty, a_mps2=empty,
                          x_px=[], y_px=[], tracked=[])
    y_px = fit.y + tracked.video.height       # height above the bottom edge of the frame
    metric = dict.fromkeys(("x_m", "y_m", "v_mps", "v_sigma_mps", "a_mps2"))
    if scale:
        k, rel = scale
        v = fit.v * k
        metric = {
            "x_m": ((fit.x - fit.x[0]) * k).tolist(),
            "y_m": ((fit.y - fit.y.min()) * k).tolist(),
            "v_mps": v.tolist(),
            "v_sigma_mps": np.minimum(np.hypot(fit.v_sigma * k, v * rel), UNKNOWN_SIGMA_MPS).tolist(),
            "a_mps2": (fit.a * k).tolist(),
        }
    return Trajectory(t=fit.t.tolist(), x_px=fit.x.tolist(), y_px=y_px.tolist(), tracked=fit.seen.tolist(), **metric)


def long_gaps(t: np.ndarray, seen: np.ndarray) -> list[tuple[int, int]]:
    """Untracked runs that are too long to bridge, as inclusive index ranges."""
    return [(a, b) for a, b in runs(~seen) if t[min(b + 1, t.size - 1)] - t[max(a - 1, 0)] > MAX_BRIDGE_S]
