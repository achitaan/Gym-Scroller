"""Ground-truth barbell simulator.

The bar follows a velocity profile that is known analytically, so every number the analysis reports can be
checked against truth that did not come from the analysis. Shared by the unit tests and the evaluation harness.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from second_attempt.contracts import (
    BarSample,
    Calibration,
    Lift,
    Point2,
    Point3,
    TrackedFrame,
    TrackedSet,
    VideoMeta,
)

FINE_HZ = 1000
WIDTH, HEIGHT = 1080, 1920
ROM_M = {Lift.squat: 0.60, Lift.bench: 0.38, Lift.deadlift: 0.55}
TOP_M = {Lift.squat: 1.34, Lift.bench: 1.00, Lift.deadlift: 0.77}
ECCENTRIC_S = {Lift.squat: 1.6, Lift.bench: 1.3, Lift.deadlift: 1.0}


@dataclass
class TrueRep:
    """For a failed rep the sticking point is where the bar stopped, as % of a full rep."""

    eccentric: tuple[float, float] | None
    concentric: tuple[float, float]
    outcome: str
    rom_m: float
    mean_velocity: float
    peak_velocity: float
    sticking_velocity: float | None
    sticking_height_pct: float | None
    pause_s: float | None
    path_deviation_m: float
    depth_m: float | None


@dataclass
class Truth:
    reps: list[TrueRep]
    t: np.ndarray            # 1 kHz clock
    y_m: np.ndarray          # bar height, up positive
    x_m: np.ndarray
    v_mps: np.ndarray
    metres_per_pixel: float  # the real scale, not the reported one
    gaps: list[tuple[float, float]] = field(default_factory=list)


def _bump(u: np.ndarray) -> np.ndarray:
    return np.sin(np.pi * np.clip(u, 0, 1)) ** 1.2


def _concentric_shape(u: np.ndarray, dip: float, at: float, double: bool) -> np.ndarray:
    shape = _bump(u) * (1 - dip * np.exp(-0.5 * ((u - at) / 0.09) ** 2))
    if double:
        shape = shape * (1 - 0.6 * dip * np.exp(-0.5 * ((u - min(at + 0.32, 0.85)) / 0.06) ** 2))
    return shape


def _failed_shape(u: np.ndarray) -> np.ndarray:
    return np.sin(np.pi * np.clip(u, 0, 1) ** 0.6) ** 1.2


def _cut_short(shape, seconds: float, rom: float, rise: float, fade: float = 0.35):
    """A miss that is a full rep until just before it stops: (seconds it lasts, its shape, height reached in % of full).

    The speed of the full rep is faded out over ``fade`` seconds, starting where that leaves exactly ``rise`` metres.
    """
    t = (np.arange(round(seconds * FINE_HZ)) + 0.5) / FINE_HZ
    v = shape(t / seconds)
    v = v * rom * FINE_HZ / v.sum()
    out = 0.5 + 0.5 * np.cos(np.pi * np.linspace(0, 1, round(fade * FINE_HZ)))
    starts = range(0, t.size - out.size, 5)
    start = min(starts, key=lambda k: abs(v[:k].sum() + (v[k:k + out.size] * out).sum() - rise * FINE_HZ))
    speed = np.concatenate([v[:start], v[start:start + out.size] * out])
    share = np.linspace(0, 1, speed.size)
    return speed.size / FINE_HZ, lambda u: np.interp(u, share, speed), lambda u: np.interp(
        u, share, np.cumsum(speed) / speed.sum() * rise / rom)


class _Builder:
    def __init__(self) -> None:
        self.v: list[np.ndarray] = []
        self.x: list[np.ndarray] = []
        self.n = 0
        self.last_x = 0.0

    @property
    def now(self) -> float:
        return self.n / FINE_HZ

    def move(self, dy: float, seconds: float, shape=_bump, x_to: float | None = None, bulge: float = 0.0,
             along=lambda u: u):
        n = max(2, round(seconds * FINE_HZ))
        u = (np.arange(n) + 0.5) / n
        profile = shape(u)
        start = self.now
        self.v.append(profile * dy * FINE_HZ / profile.sum())
        target = self.last_x if x_to is None else x_to
        ease = u * u * (3 - 2 * u)
        self.x.append(self.last_x + (target - self.last_x) * ease + bulge * np.sin(np.pi * along(u)) ** 2)
        self.last_x = target
        self.n += n
        return start, self.now

    def hold(self, seconds: float):
        return self.move(0.0, seconds)


def simulate_set(
    lift: Lift | str,
    reps: int,
    fail_last: bool = False,
    noise_px: float = 1.0,
    seed: int = 0,
    *,
    fps: float = 30.0,
    first_velocity: float = 0.45,
    velocity_decay: float = 0.08,
    velocities: Sequence[float] | None = None,
    rom_m: float | None = None,
    dip: float = 0.55,
    dip_at: float = 0.45,
    double_dip: bool = False,
    pause_s: float = 0.0,
    top_hold_s: float = 0.8,
    fail_fraction: float = 0.4,
    sudden_miss: bool = False,
    walkout: bool = False,
    rerack: bool = False,
    drift_m: float = 0.03,
    drift_growth_m: float = 0.0,
    gaps: Sequence[tuple[float, float]] = (),
    metres_per_pixel: float = 0.003,
    sigma_rel: float = 0.02,
    scale_error: float = 0.0,
    calibrated: bool = True,
    pose: bool = True,
    pose_noise_px: float = 4.0,
    camera_drift_px: float = 0.0,
    max_depth_deg: float = 95.0,
) -> tuple[TrackedSet, Truth]:
    """Simulate one set. ``scale_error`` is the relative error of the REPORTED scale (0.03 = 3 % too large).

    ``gaps`` are (start_s, end_s) spans in which the bar is not seen. A ``sudden_miss`` has the speed and the path of a
    full rep until just before it stops; otherwise a missed rep is slow from the start.
    """
    lift = Lift(lift)
    rng = np.random.default_rng(seed)
    rom = rom_m or ROM_M[lift]
    speeds = list(velocities) if velocities is not None else [
        first_velocity * (1 - velocity_decay) ** i for i in range(reps)]
    b = _Builder()
    b.hold(0.8)
    deadlift = lift == Lift.deadlift
    if walkout and not deadlift:
        b.move(0.06, 0.6)
        b.move(0.0, 1.4, x_to=-0.40 if lift == Lift.squat else -0.15)
        b.move(-0.01, 0.3)
        b.move(0.01, 0.3)
        b.hold(0.8)
    spans = []
    for i in range(reps):
        failed = fail_last and i == reps - 1
        bulge = drift_m + drift_growth_m * i
        mean_v = speeds[i]
        ecc = None if deadlift else b.move(-rom, ECCENTRIC_S[lift])
        if pause_s and not deadlift:
            b.hold(pause_s)
        full = lambda u: _concentric_shape(u, dip, dip_at, double_dip)  # noqa: E731
        if failed:
            rise = rom * fail_fraction
            seconds, shape, along = _cut_short(full, rom / mean_v, rom, rise) if sudden_miss else (
                rise / (0.5 * mean_v), _failed_shape, lambda u: u)
            con = b.move(rise, seconds, shape=shape, bulge=bulge, along=along)
            b.hold(0.4)
            down = b.move(-rise, 0.6)
        else:
            con = b.move(rom, rom / mean_v, shape=full, bulge=bulge)
            b.hold(top_hold_s)
            down = b.move(-rom, ECCENTRIC_S[lift]) if deadlift else None
            if deadlift:
                b.hold(0.7)
        spans.append((down if deadlift else ecc, con, failed))
    if rerack and not deadlift and not fail_last:
        b.move(0.0, 1.4, x_to=0.0)
        b.move(-0.06, 0.5)
    b.hold(0.8)

    v = np.concatenate(b.v)
    x = np.concatenate(b.x)
    t = (np.arange(v.size) + 0.5) / FINE_HZ
    start_height = TOP_M[lift] - (rom if deadlift else 0.0) - (0.06 if walkout and not deadlift else 0.0)
    y = start_height + np.cumsum(v) / FINE_HZ

    true_reps = []
    for ecc, con, failed in spans:
        i0, i1 = round(con[0] * FINE_HZ), round(con[1] * FINE_HZ)
        seg_v, seg_y, seg_x = v[i0:i1], y[i0:i1], x[i0:i1]
        travelled = seg_y[-1] - seg_y[0]
        minima = np.flatnonzero((seg_v[1:-1] < seg_v[:-2]) & (seg_v[1:-1] <= seg_v[2:])) + 1
        stick = None if failed or minima.size == 0 else int(minima[0])
        true_reps.append(TrueRep(
            eccentric=ecc, concentric=con, outcome="failed" if failed else "completed", rom_m=float(travelled),
            mean_velocity=float(travelled / (con[1] - con[0])), peak_velocity=float(seg_v.max()),
            sticking_velocity=0.0 if failed else None if stick is None else float(seg_v[stick]),
            sticking_height_pct=(100 * fail_fraction if failed else None if stick is None
                                 else float(100 * (seg_y[stick] - seg_y[0]) / travelled)),
            pause_s=None if deadlift else pause_s,
            path_deviation_m=float(np.max(np.abs(seg_x - seg_x[0]))),
            depth_m=-0.42 * float(np.cos(np.radians(max_depth_deg))) if lift == Lift.squat else None))

    n_frames = int(t[-1] * fps)
    times = np.arange(n_frames) / fps
    times[1:] += rng.uniform(-0.12, 0.12, n_frames - 1) / fps       # phones do not deliver a perfect clock
    height = np.interp(times, t, y)
    across = np.interp(times, t, x)
    camera = np.linspace(0, camera_drift_px, n_frames)
    bar_px = 540 + across / metres_per_pixel + camera + rng.normal(0, noise_px, n_frames)
    bar_py = 1700 - height / metres_per_pixel + rng.normal(0, noise_px, n_frames)
    hidden = np.zeros(n_frames, bool)
    for a, z in gaps:
        hidden |= (times >= a) & (times <= z)

    frames = []
    for k in range(n_frames):
        image = world = None
        if pose:
            joints = _pose(lift, float(height[k]), float(across[k]), rom, max_depth_deg)
            hips = (joints[23] + joints[24]) / 2
            image = [Point2(x=float(540 + p[0] / metres_per_pixel + camera[k] + rng.normal(0, pose_noise_px)),
                            y=float(1700 - p[1] / metres_per_pixel + rng.normal(0, pose_noise_px)),
                            score=0.95) for p in joints]
            wn = pose_noise_px * metres_per_pixel
            world = [Point3(x=float(p[0] - hips[0] + rng.normal(0, wn)), y=float(-(p[1] - hips[1]) + rng.normal(0, wn)),
                            z=float(-(p[2] - hips[2]) + rng.normal(0, wn)), score=0.95) for p in joints]
        bar = (BarSample(x=None, y=None, score=0.0) if hidden[k] else
               BarSample(x=float(bar_px[k]), y=float(bar_py[k]), radius=0.225 / metres_per_pixel, score=0.9))
        frames.append(TrackedFrame(t=float(times[k]), bar=bar, pose=image, world=world))

    calibration = (Calibration(method="plate_diameter", metres_per_pixel=metres_per_pixel * (1 + scale_error),
                               sigma_rel=sigma_rel) if calibrated else Calibration(method="none"))
    tracked = TrackedSet(
        lift=lift, calibration=calibration, frames=frames, runtime="simulator",
        pose_model="simulated" if pose else None, bar_model="simulated",
        video=VideoMeta(width=WIDTH, height=HEIGHT, fps=fps, duration_s=float(times[-1]), analysed_fps=fps))
    return tracked, Truth(true_reps, t, y, x, v, metres_per_pixel, list(gaps))


def _pose(lift: Lift, bar_y: float, bar_x: float, rom: float, max_depth_deg: float) -> np.ndarray:
    """33 joints (x right, y up, z toward camera, metres) of a side-on lifter whose feet do not move."""
    q = float(np.clip((TOP_M[lift] - bar_y) / rom, 0, 1))
    if lift == Lift.bench:
        shoulder = np.array([0.0, 0.52])
        hip, knee, ankle = np.array([0.50, 0.50]), np.array([0.90, 0.48]), np.array([0.92, 0.08])
        wrist = np.array([bar_x, bar_y])
        elbow = _two_link(shoulder, wrist, 0.30, 0.26)
    else:
        shin, thigh = (30.0, max_depth_deg) if lift == Lift.squat else (20.0, 60.0)
        ankle = np.array([-0.05, 0.08])
        a, h = np.radians(shin * q), np.radians(thigh * q)
        knee = ankle + 0.42 * np.array([np.sin(a), np.cos(a)])
        hip = knee + 0.42 * np.array([-np.sin(h), np.cos(h)])
        above_bar = 0.0 if lift == Lift.squat else 0.57
        lean = np.arccos(np.clip((bar_y + above_bar - (hip[1] - 0.08)) / 0.50, 0.05, 1.0))
        shoulder = hip + 0.50 * np.array([np.sin(lean), np.cos(lean)])
        wrist = np.array([bar_x, bar_y])
        elbow = (shoulder + wrist) / 2 + (np.array([-0.05, -0.20]) if lift == Lift.squat else 0.0)
    head = shoulder + (np.array([-0.2, 0.0]) if lift == Lift.bench else np.array([0.05, 0.22]))
    toe, heel = ankle + np.array([0.18, -0.06]), ankle + np.array([-0.05, -0.05])
    out = np.zeros((33, 3))
    out[:11, :2] = head
    for left, point in ((11, shoulder), (13, elbow), (15, wrist), (17, wrist), (19, wrist), (21, wrist),
                        (23, hip), (25, knee), (27, ankle), (29, heel), (31, toe)):
        half_width = 0.18 if left < 23 else 0.13
        out[left] = [*point, half_width]
        out[left + 1] = [*point, -half_width]
    return out


def _two_link(a: np.ndarray, b: np.ndarray, la: float, lb: float) -> np.ndarray:
    d = b - a
    dist = float(np.clip(np.linalg.norm(d), abs(la - lb) + 1e-3, la + lb - 1e-3))
    unit = d / np.linalg.norm(d)
    along = (la**2 - lb**2 + dist**2) / (2 * dist)
    off = np.sqrt(max(la**2 - along**2, 0.0))
    return a + along * unit + off * np.array([unit[1], -unit[0]])
