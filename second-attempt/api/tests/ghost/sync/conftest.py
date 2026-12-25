"""Analytic reps, independent of ghost.synth. Pixel noise goes through the real motion smoother."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pytest

from second_attempt.contracts import Calibration, Lift, Measure, PhaseSpan, Point2, RepOutcome, VideoMeta
from second_attempt.ghost.contracts import (
    CameraReport,
    CompareRequest,
    GhostFrame,
    GhostRep,
    GhostTrack,
    PerspectiveReport,
    RepRef,
    TrackState,
)
from second_attempt.ghost.motion import build_motion
from second_attempt.ghost.sync import RepSlice

DT = 1e-3
PX = 300.0
BOUNDARY = 0.02


@dataclass
class Truth:
    t: np.ndarray
    x: np.ndarray
    y: np.ndarray
    v: np.ndarray
    ecc: tuple[float, float] | None
    conc: tuple[float, float]
    onset: float | None


def _shape(n: int, sticking: float) -> np.ndarray:
    u = np.linspace(0, 1, n)
    return np.sin(np.pi * u) ** 0.8 * (1 - sticking * np.exp(-0.5 * ((u - 0.5) / 0.12) ** 2))


def truth(
    *,
    con_s=1.4,
    ecc_s=1.5,
    pause_s=0.3,
    rom=0.55,
    sticking=0.4,
    slow_from=None,
    slow_by=0.0,
    drift_from=None,
    drift=0.0,
    stop_at=None,
    lead=0.6,
) -> Truth:
    """slow_from: seconds into the concentric from where speed is lowered by slow_by m/s (0.12 s ramp).
    drift_from: seconds from where the bar moves drift metres to the right (0.24 s ramp).
    stop_at: fraction of rom where a failed rep stalls; it then falls back down."""
    n = int(con_s / DT)
    v = _shape(n, sticking)
    v *= rom / (v.sum() * DT)
    if slow_from is not None:
        k = int(slow_from / DT)
        h, i, out, phase = 0.0, 0, [], 0.0
        while phase < n - 1 and i < 10 * n:
            base = float(np.interp(phase, np.arange(n), v))
            ramp = np.clip((i - k) * DT / 0.12, 0, 1)
            q = max(base - slow_by * ramp * min(1, base / 0.15), 0.3 * base)
            out.append(q)
            phase += q / base if base > 1e-4 else 1
            h += q * DT
            i += 1
        v = np.array(out)
    if stop_at is not None:
        y = np.cumsum(v) * DT
        k = int(np.searchsorted(y, 0.7 * stop_at * rom))
        m = int(2 * (stop_at * rom - y[k]) / v[k] / DT)
        v = np.r_[v[:k], v[k] * (1 - np.arange(m) / m)]
    con = len(v) * DT
    e = np.sin(np.pi * np.linspace(0, 1, int(ecc_s / DT)))
    e *= -rom / (e.sum() * DT)
    parts = [np.zeros(int(lead / DT)), e, np.zeros(int(pause_s / DT)), v]
    if stop_at is not None:
        b = np.sin(np.pi * np.linspace(0, 1, 500))
        parts.append(-b * stop_at * rom / (b.sum() * DT))
    parts.append(np.zeros(500))
    vv = np.concatenate(parts)
    y = np.cumsum(vv) * DT
    y -= y.min()
    t = np.arange(len(vv)) * DT
    c0 = lead + ecc_s + pause_s
    x = 0.03 * np.sin(np.pi * np.clip(y / rom, 0, 1)) ** 2
    if drift_from is not None:
        s = np.clip((t - c0 - drift_from) / 0.24, 0, 1)
        x = x + drift * s * s * (3 - 2 * s)
    on = slow_from if slow_from is not None else drift_from
    return Truth(t, x, y, vv, (lead, lead + ecc_s), (c0, c0 + con), None if on is None else c0 + on)


def _pose(t: np.ndarray, facing: int, knee: float, w: float) -> list[list[Point2]]:
    """Standing figure with a fixed knee angle; faces image right (+1) or left (-1)."""
    a = np.radians(180 - knee)
    pts = {n: (0.0, 0.0) for n in range(33)}
    j = {"ankle": (0, 0), "knee": (0, 120), "hip": (-120 * np.sin(a), 120 + 120 * np.cos(a))}
    j["shoulder"] = (j["hip"][0] + 30, j["hip"][1] + 140)
    j["elbow"], j["wrist"] = (
        (j["shoulder"][0] + 10, j["shoulder"][1] - 80),
        (j["shoulder"][0] + 60, j["hip"][1]),
    )
    for base, n in ((11, "shoulder"), (13, "elbow"), (15, "wrist"), (23, "hip"), (25, "knee"), (27, "ankle")):
        pts[base] = pts[base + 1] = j[n]
    pts[29] = pts[30] = (-15, -5)
    pts[31] = pts[32] = (45, -8)
    pts[7] = pts[8] = (j["shoulder"][0], j["shoulder"][1] + 50)
    pts[0] = (j["shoulder"][0] + 25, j["shoulder"][1] + 48)
    row = [Point2(x=w / 2 + facing * p[0], y=900 - p[1], score=0.9) for _, p in sorted(pts.items())]
    return [row for _ in t]


def rep_slice(
    tr: Truth | None = None,
    *,
    rec="a",
    rep=1,
    lift=Lift.squat,
    label=None,
    fps=30.0,
    noise=0.5,
    seed=0,
    t0=0.0,
    sigma_rel=0.015,
    calibrated=True,
    plate=0.45,
    scale_error=0.0,
    outcome=None,
    jitter=0.0,
    gap=None,
    mirror=False,
    facing=0,
    knee=120.0,
    **kw,
) -> RepSlice:
    """gap: (from, to) seconds into the concentric where the bar is not seen. t0 shifts the media clock."""
    failed = kw.get("stop_at") is not None
    tr = tr or truth(**kw)
    rng = np.random.default_rng(seed)
    t = np.arange(rng.uniform(0, 1 / fps), tr.t[-1], 1 / fps)
    sx = -1.0 if mirror else 1.0
    px = 400 + sx * PX * np.interp(t, tr.t, tr.x) + rng.normal(0, noise, len(t))
    py = 900 - PX * np.interp(t, tr.t, tr.y) + rng.normal(0, noise, len(t))
    pose = _pose(t, facing, knee, 720) if facing else [None] * len(t)
    frames = []
    for i, q in enumerate(t):
        lost = gap is not None and gap[0] <= q - tr.conc[0] <= gap[1]
        frames.append(
            GhostFrame(
                i=i,
                t=q + t0,
                x=None if lost else px[i],
                y=None if lost else py[i],
                cx=None if lost else px[i],
                cy=None if lost else py[i],
                sx=0.225 * PX,
                sy=0.225 * PX,
                sigma_px=None if lost else max(noise, 0.05),
                score=0.0 if lost else 0.9,
                state=TrackState.lost if lost else TrackState.detected,
                pose=pose[i],
            )
        )
    cal = (
        Calibration(
            method="plate_diameter",
            metres_per_pixel=(1 + scale_error) / PX,
            sigma_rel=sigma_rel,
            plate_diameter_m=plate,
        )
        if calibrated
        else Calibration(method="none", plate_diameter_m=None)
    )
    if not calibrated:
        for f in frames:
            f.sx = f.sy = None
    track = GhostTrack(
        video=VideoMeta(width=720, height=1280, fps=fps, duration_s=t[-1] + t0 + 1, analysed_fps=fps),
        calibration=cal,
        camera=CameraReport(compensated=False, max_shift_px=0, residual_px=0),
        perspective=PerspectiveReport(corrected=False, method="none"),
        frames=frames,
        coverage=1.0,
        bar_model="analytic",
    )
    motion = build_motion(track)
    c0 = tr.conc[0] + t0 + (rng.normal(0, jitter) if jitter else 0)
    c1 = tr.conc[1] + t0
    none = Measure.missing("m", "not needed in this test")
    r = GhostRep(
        index=rep,
        start_s=tr.ecc[0] + t0,
        end_s=min(c1 + (0.3 if not failed else 0.4), motion.t[-1]),
        eccentric=PhaseSpan(start_s=tr.ecc[0] + t0, end_s=tr.ecc[1] + t0),
        pause=PhaseSpan(start_s=tr.ecc[1] + t0, end_s=c0),
        concentric=PhaseSpan(start_s=c0, end_s=c1),
        order="eccentric_first",
        outcome=outcome or (RepOutcome.failed if failed else RepOutcome.completed),
        outcome_confidence=0.9,
        boundary_sigma_s=BOUNDARY,
        confidence=0.9,
        rom=none,
        mean_velocity=none,
        peak_velocity=none,
        concentric_duration=none,
        eccentric_duration=none,
        pause_duration=none,
        drift=none,
    )
    return RepSlice(
        ref=RepRef(recording_id=rec, rep=rep),
        label=label or f"Squat {rec}",
        lift=lift,
        load_kg=100.0,
        track=track,
        motion=motion,
        rep=r,
    )


def request(sub: RepSlice, refs: list[RepSlice], mode: str, kind="vs_reference", **kw) -> CompareRequest:
    return CompareRequest(kind=kind, mode=mode, subject=sub.ref, references=[r.ref for r in refs], **kw)


@pytest.fixture
def pair():
    return rep_slice(rec="a", seed=1), rep_slice(rec="b", seed=2)
