"""Bar trajectories with known truth.

Velocity is the primitive. It is defined on a 1 kHz grid and integrated once for position and
differentiated once for acceleration, so x, y, v and a agree with each other to grid precision.
y is UP and starts at 0 at the lowest point of the rep; x is image-right. Everything is SI.

Definitions that evaluation relies on:
- concentric start: the instant velocity first becomes positive after the bottom.
- concentric end: lockout (velocity back to 0). In a failed rep: the highest point, where the bar reverses.
- onset: the instant the injected change begins. It has zero size there and reaches full size
  ``ONSET_RAMP_S`` later, so any detector with a noise floor must fire later than this.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from second_attempt.contracts import Calibration, Lift, PhaseSpan, Point2, RepOutcome, VideoMeta
from second_attempt.ghost.contracts import (
    CameraReport,
    GhostFrame,
    GhostTrack,
    PerspectiveReport,
    TrackState,
)

DT = 1e-3
PLATE_R_M = 0.225
ONSET_RAMP_S = 0.12
HOLD_S = 0.4  # stationary tail in every rep
_ROM = {Lift.squat: 0.55, Lift.bench: 0.38, Lift.deadlift: 0.55}
_BASE = {Lift.squat: 1.42, Lift.bench: 1.10, Lift.deadlift: 0.225}  # top, top, bottom bar height


@dataclass(frozen=True)
class Onset:
    """A change injected into the concentric.

    channel "horizontal": bar drifts ``magnitude`` metres further to the right and stays there.
    channel "velocity": ``magnitude`` m/s is added (use a negative number for slower).
    channel "elapsed": the bar slows to a near stop and loses about ``magnitude`` seconds.
    Give time_s (after concentric start) or height (fraction of ROM).
    """

    time_s: float | None = None
    height: float | None = None
    channel: str = "velocity"
    magnitude: float = -0.12


@dataclass(frozen=True)
class SynthRep:
    lift: Lift
    t: np.ndarray  # seconds from rep start, 1 kHz
    x: np.ndarray
    y: np.ndarray
    vx: np.ndarray
    vy: np.ndarray
    ay: np.ndarray
    start_s: float
    end_s: float
    eccentric: PhaseSpan | None
    pause: PhaseSpan | None
    concentric: PhaseSpan
    outcome: RepOutcome
    order: str
    rom_m: float  # intended full ROM
    load_ratio: float
    onset_s: float | None = None
    onset: Onset | None = None

    @property
    def v(self) -> np.ndarray:
        return self.vy

    @property
    def a(self) -> np.ndarray:
        return self.ay


@dataclass(frozen=True)
class TruthRep:
    index: int
    start_s: float
    end_s: float
    eccentric: PhaseSpan | None
    pause: PhaseSpan | None
    concentric: PhaseSpan
    outcome: RepOutcome
    order: str
    rom_m: float  # achieved concentric travel
    mean_velocity: float
    peak_velocity: float
    onset_s: float | None


@dataclass
class SynthTruth:
    lift: Lift
    fps: float
    t: np.ndarray  # per frame, raw media seconds
    x: np.ndarray  # metres, right
    y: np.ndarray  # metres, up, lowest = 0
    vx: np.ndarray
    vy: np.ndarray
    ay: np.ndarray
    bar_height: np.ndarray  # metres above the floor
    plate_px: np.ndarray  # (n, 2) true centre in the delivered image
    stable_px: np.ndarray  # (n, 2) without camera motion
    camera: np.ndarray  # (n, 2, 3) affine, stable px -> delivered px
    occluded: np.ndarray  # plate centre hidden
    reps: list[TruthRep]
    px_per_m: float
    size: tuple[int, int]  # width, height
    yaw_deg: float = 0.0
    radius_px: np.ndarray | None = None  # (n, 2) half width, half height
    pose_px: list[np.ndarray] = field(default_factory=list)  # (33, 3) per frame, delivered px

    @property
    def occlusions(self) -> np.ndarray:
        return self.occluded


def _smooth(u):
    u = np.clip(u, 0.0, 1.0)
    return u * u * u * (u * (6 * u - 15) + 10)


def _concentric_shape(lift: Lift, depth: float) -> np.ndarray:
    """Velocity against normalised concentric time, 0..1, arbitrary scale."""
    s = np.linspace(0, 1, 2001)
    a, b, s0, w = {
        Lift.squat: (0.75, 0.75, 0.46, 0.13),  # drive, sticking a bit above parallel, second peak
        Lift.bench: (0.60, 0.70, 0.42, 0.13),  # quick off the chest, mid-range sticking
        Lift.deadlift: (0.85, 0.60, 0.55, 0.14),  # slow break off the floor, sticking near the knee
    }[lift]
    return s**a * (1 - s) ** b * (1 - depth * np.exp(-0.5 * ((s - s0) / w) ** 2))


def _horizontal(lift: Lift, h: np.ndarray, drift: float) -> np.ndarray:
    """Bar path as a function of height, so down and up share the bottom position."""
    if lift is Lift.bench:  # touches low on the chest, locks out over the shoulder
        return drift * (1 - _smooth(h)) * 1.0
    if lift is Lift.squat:
        return drift * np.sin(np.pi * h) ** 2 * (1 - 0.35 * h)
    return -drift * _smooth(h * 1.15)  # deadlift: back toward the lifter


def make_rep(
    lift: Lift | str,
    *,
    fps: float = 30,  # kept for signature parity; reps are fps independent
    load_ratio: float = 0.8,
    fail: bool = False,
    sticking_depth: float = 0.4,
    rom_m: float | None = None,
    drift_m: float = 0.03,
    ecc_s: float = 1.5,
    pause_s: float = 0.3,
    con_s: float = 1.4,
    onset: Onset | tuple | None = None,
    seed: int = 0,
) -> SynthRep:
    """One rep. ``con_s`` is the clean concentric duration; an onset changes it.

    ``rom_m`` None means 0.55 m for squat and deadlift, 0.38 m for bench. ``load_ratio`` deepens the
    sticking region (x1 at 0.8). ``onset`` may be a tuple (time_s, channel, magnitude).
    """
    lift = Lift(lift)
    if isinstance(onset, tuple):
        onset = Onset(time_s=onset[0], channel=onset[1], magnitude=onset[2])
    rng = np.random.default_rng(seed)
    rom = _ROM[lift] if rom_m is None else rom_m
    depth = float(np.clip(sticking_depth * (1 + 1.25 * (load_ratio - 0.8)), 0, 0.95))

    # clean concentric: velocity as a function of time
    shape = _concentric_shape(lift, depth)
    n = max(int(round(con_s / DT)), 20)
    vc = np.interp(np.linspace(0, 1, n + 1), np.linspace(0, 1, shape.size), shape)
    vc *= rom / (np.trapezoid(vc) * DT)
    yc = np.concatenate([[0], np.cumsum((vc[1:] + vc[:-1]) / 2) * DT])
    onset_rel: float | None = None
    if onset is not None:
        if onset.time_s is not None:
            onset_rel = float(onset.time_s)
        else:
            onset_rel = float(np.interp((onset.height or 0.4) * rom, yc, np.arange(n + 1) * DT))
        if not 0 <= onset_rel < con_s:
            raise ValueError("onset must lie inside the concentric")

    if fail:  # stall at mid height, brief grind, then the bar drops
        stop_h = rom * float(rng.uniform(0.38, 0.55))
        k = int(np.searchsorted(yc, stop_h * 0.72))
        up = vc[:k].copy()
        left = stop_h - yc[k]
        tau = 2.2 * left / max(vc[k - 1], 0.05)
        m = int(tau / DT)
        dec = vc[k - 1] * (1 - np.arange(1, m + 1) / m) ** 1.2
        vc = np.concatenate([up, dec])
        yc = np.concatenate([[0], np.cumsum((vc[1:] + vc[:-1]) / 2) * DT])
    elif onset is not None and onset.channel in ("velocity", "vertical", "acceleration", "elapsed"):
        out_v, h, i = [], 0.0, 0
        k0 = int(onset_rel / DT)
        tail = max(vc.max() * 0.08, 0.02)
        phase = 0.0  # clean-profile index: position on the original curve
        while h < rom * 0.9999 and i < 20 * n:
            base = float(np.interp(phase, np.arange(n + 1), vc))
            v = base
            step = 1.0
            if i >= k0:
                ramp = float(_smooth((i - k0) * DT / ONSET_RAMP_S))
                if onset.channel == "elapsed":
                    width = max(onset.magnitude, 0.02) + ONSET_RAMP_S
                    gate = ramp * float(_smooth(((k0 * DT + width) - i * DT) / ONSET_RAMP_S + 1))
                    v = base * (1 - 0.97 * gate)
                else:
                    # fades in and, near lockout, back out with the clean velocity
                    v = base + onset.magnitude * ramp * min(1.0, base / (0.35 * vc.max()))
                v = max(v, min(base, 0.12 * base + tail * 0.3))
                step = v / base if base > 1e-6 else 1.0
            phase = min(phase + step, n - 1e-3) if phase < n - 2 else phase + 1
            if phase >= n:
                break
            out_v.append(v)
            h += v * DT
            i += 1
        vc = np.array(out_v)
        if vc[-1] > 1e-3:
            vc = np.concatenate([vc, vc[-1] * (1 - np.linspace(0, 1, 40))])
        vc[-1] = 0.0
        yc = np.concatenate([[0], np.cumsum((vc[1:] + vc[:-1]) / 2) * DT])
        if onset.channel != "elapsed":  # close the last few mm in the tail, after the onset
            j = min(k0 + int(ONSET_RAMP_S / DT), vc.size - 2)
            w = np.zeros(vc.size)
            w[j:] = np.sin(np.linspace(0, np.pi, vc.size - j)) ** 2
            vc = np.maximum(vc + w * (rom - yc[-1]) / max(w.sum() * DT, 1e-6), 0)
            yc = np.concatenate([[0], np.cumsum((vc[1:] + vc[:-1]) / 2) * DT])

    def descend(height: float, dur: float) -> np.ndarray:
        s = np.linspace(0, 1, max(int(round(dur / DT)), 20) + 1)
        v = s**1.1 * (1 - s) ** 0.8
        return -v * height / (np.trapezoid(v) * DT)

    hold = np.zeros(int(HOLD_S / DT))
    pause = np.zeros(max(int(round(pause_s / DT)), 1))
    parts: list[np.ndarray]
    if lift is not Lift.deadlift:
        ve = descend(rom, ecc_s)
        parts = [ve, pause, vc]
        if fail:
            parts += [descend(yc[-1], 0.55)]
        parts += [hold]
        y0 = rom
        te, tp, tc = ve.size * DT, pause.size * DT, vc.size * DT
        ecc, pau = PhaseSpan(start_s=0, end_s=te), PhaseSpan(start_s=te, end_s=te + tp)
        con = PhaseSpan(start_s=te + tp, end_s=te + tp + tc)
        end = con.end_s + (0.55 if fail else 0)
        order = "eccentric_first"
    else:
        top = np.zeros(max(int(round((0.05 if fail else max(pause_s, 0.3)) / DT)), 1))
        ve = descend(yc[-1], 0.55 if fail else ecc_s)
        parts = [vc, top, ve, hold]
        y0 = 0.0
        tc = vc.size * DT
        con = PhaseSpan(start_s=0, end_s=tc)
        pau = PhaseSpan(start_s=tc, end_s=tc + top.size * DT)
        ecc = PhaseSpan(start_s=pau.end_s, end_s=pau.end_s + ve.size * DT)
        end = ecc.end_s
        order = "concentric_first"
    vy = np.concatenate(parts)
    t = np.arange(vy.size) * DT
    y = y0 + np.concatenate([[0], np.cumsum((vy[1:] + vy[:-1]) / 2) * DT])
    y = np.maximum(y, 0)
    x = _horizontal(lift, np.clip(y / rom, 0, 1), drift_m)
    # slow personal wobble that vanishes with height change, so it never adds motion while holding
    x += 0.10 * drift_m * np.sin(2 * np.pi * (y / rom) + rng.uniform(0, 2 * np.pi))
    if onset is not None and onset.channel == "horizontal" and not fail:
        t0 = con.start_s + onset_rel
        fade = 1 - _smooth((t - con.end_s) / HOLD_S)
        x += onset.magnitude * _smooth((t - t0) / (2 * ONSET_RAMP_S)) * fade
    x -= x[0]
    return SynthRep(
        lift=lift,
        t=t,
        x=x,
        y=y,
        vx=np.gradient(x, DT),
        vy=vy,
        ay=np.gradient(vy, DT),
        start_s=0.0,
        end_s=end,
        eccentric=ecc,
        pause=pau,
        concentric=con,
        outcome=RepOutcome.failed if fail else RepOutcome.completed,
        order=order,
        rom_m=rom,
        load_ratio=load_ratio,
        onset=onset,
        onset_s=None if onset_rel is None or fail else con.start_s + onset_rel,
    )


# ---------- lifter ----------
def _circle_meet(p, rp, q, rq, sign):
    """Point at distance rp from p and rq from q. Clamped when they do not reach."""
    p, q = np.asarray(p, float), np.asarray(q, float)
    d = np.linalg.norm(q - p)
    u = (q - p) / max(d, 1e-9)
    a = np.clip((rp**2 - rq**2 + d**2) / (2 * max(d, 1e-9)), -rp, rp)
    h = np.sqrt(max(rp**2 - a**2, 0.0))
    return p + a * u + sign * h * np.array([-u[1], u[0]])


def lifter_joints(lift: Lift | str, bar_x: float, bar_h: float, depth: float) -> dict[str, np.ndarray]:
    """Sagittal joints in metres (x right = forward for squat and deadlift, y up from the floor).

    ``depth`` is 0 at lockout and 1 at the bottom. Bar position is honoured exactly at the hands.
    """
    lift = Lift(lift)
    bar = np.array([bar_x, bar_h])
    if lift is Lift.bench:  # head to the right, feet to the left
        shoulder = np.array([0.02, 0.55])
        wrist = bar + [0, -0.03]
        elbow = _circle_meet(shoulder, 0.30, wrist, 0.27, 1)
        hip, knee = np.array([-0.52, 0.52]), np.array([-0.90, 0.56])
        ankle = np.array([-0.84, 0.10])
        head, toe = np.array([0.27, 0.60]), np.array([-1.02, 0.04])
    else:
        ankle = np.array([-0.05, 0.09])
        toe = np.array([0.15, 0.03])
        if lift is Lift.squat:
            shoulder = bar + [0.05, 0.02]
            lean = 0.05 + 0.50 * depth
        else:
            shoulder = bar + [-0.02 + 0.03 * depth, 0.60]
            lean = 0.03 + 0.22 * depth
        knee = ankle + 0.43 * np.array([np.sin(lean), np.cos(lean)])
        hip = _circle_meet(knee, 0.44, shoulder, 0.52, 1)
        if hip[0] > max(knee[0], shoulder[0]) or hip[1] < 0.1:
            hip = _circle_meet(knee, 0.44, shoulder, 0.52, -1)
        up = (shoulder - hip) / max(np.linalg.norm(shoulder - hip), 1e-6)
        head = shoulder + 0.23 * (0.75 * up + 0.25 * np.array([0.3, 1.0]))
        if lift is Lift.squat:
            wrist = bar + [0.06, 0.0]
            elbow = shoulder + [-0.07, -0.25]
        else:
            wrist = bar.copy()
            elbow = (shoulder + wrist) / 2
    return {
        "head": head,
        "shoulder": shoulder,
        "elbow": elbow,
        "wrist": wrist,
        "hip": hip,
        "knee": knee,
        "ankle": ankle,
        "toe": toe,
        "bar": bar,
    }


def _landmarks(j: dict[str, np.ndarray]) -> np.ndarray:
    """(33, 2) BlazePose order in metres, both sides on top of each other."""
    out = np.tile(j["head"], (33, 1)).astype(float)
    out[0] += [0.08, -0.01]
    for a, name in (
        (11, "shoulder"),
        (13, "elbow"),
        (15, "wrist"),
        (17, "wrist"),
        (19, "wrist"),
        (21, "wrist"),
        (23, "hip"),
        (25, "knee"),
        (27, "ankle"),
        (29, "ankle"),
        (31, "toe"),
    ):
        out[a] = out[a + 1] = j[name]
    out[29:31] += [-0.05, -0.05]
    return out


# ---------- timeline ----------
def _timeline(reps: Sequence[SynthRep], lead_s: float, gap_s: float, tail_s: float):
    """Join reps on one 1 kHz clock. Heights are aligned at the hold position."""
    lift = reps[0].lift
    top = lift is not Lift.deadlift
    if any(r.outcome is RepOutcome.failed for r in reps[:-1]):
        raise ValueError("only the last rep can fail")
    xs, ys, truth = [], [], []
    base = _BASE[lift]
    clock = 0.0

    def hold(sec, x, y):
        nonlocal clock
        n = int(round(sec / DT))
        xs.append(np.full(n, x))
        ys.append(np.full(n, y))
        clock += n * DT

    hold(lead_s, 0.0, base)
    for k, r in enumerate(reps):
        off = base - r.rom_m if top else base
        t0 = clock

        def sh(p, t0=t0):
            return None if p is None else PhaseSpan(start_s=p.start_s + t0, end_s=p.end_s + t0)

        m = (r.t >= r.concentric.start_s) & (r.t <= r.concentric.end_s)
        rise = float(r.y[m][-1] - r.y[m][0])
        truth.append(
            TruthRep(
                index=k + 1,
                start_s=t0 + r.start_s,
                end_s=t0 + r.end_s,
                eccentric=sh(r.eccentric),
                pause=sh(r.pause),
                concentric=sh(r.concentric),
                outcome=r.outcome,
                order=r.order,
                rom_m=rise,
                mean_velocity=rise / (r.concentric.end_s - r.concentric.start_s),
                peak_velocity=float(r.vy[m].max()),
                onset_s=None if r.onset_s is None else t0 + r.onset_s,
            )
        )
        xs.append(r.x - r.x[0])
        ys.append(r.y + off)
        clock += r.t.size * DT
        last = k == len(reps) - 1
        hold(tail_s if last else gap_s, xs[-1][-1], ys[-1][-1])
    x, h = np.concatenate(xs), np.concatenate(ys)
    # x returns to 0 between reps because every path is a function of height
    return np.arange(x.size) * DT, x, h, truth


def _frame_times(duration: float, fps: float, vfr: bool, rng) -> np.ndarray:
    n = int(np.floor(duration * fps))
    t = np.arange(n) / fps
    if vfr:  # phone style: jitter plus a few dropped frames
        t = t + np.concatenate([[0], rng.normal(0, 0.12 / fps, n - 1).clip(-0.3 / fps, 0.3 / fps)])
        keep = rng.random(n) > 0.03
        keep[0] = True
        t = t[keep]
    return t


def _sample_truth(reps, t, tl, truth, fps, size, px_per_m) -> SynthTruth:
    tg, xg, hg = tl
    vx, vy = np.gradient(xg, DT), np.gradient(hg, DT)
    ay = np.gradient(vy, DT)

    def at(a):
        return np.interp(t, tg, a)

    h = at(hg)
    n = t.size
    return SynthTruth(
        lift=reps[0].lift,
        fps=fps,
        t=t,
        x=at(xg),
        y=h - hg.min(),
        vx=at(vx),
        vy=at(vy),
        ay=at(ay),
        bar_height=h,
        plate_px=np.zeros((n, 2)),
        stable_px=np.zeros((n, 2)),
        camera=np.tile(np.eye(3)[:2], (n, 1, 1)),
        occluded=np.zeros(n, bool),
        reps=truth,
        px_per_m=px_per_m,
        size=size,
    )


def make_track(
    reps: Sequence[SynthRep] | SynthRep,
    *,
    fps: float = 30,
    px_per_m: float = 300,
    noise_px: float = 0.5,
    dropout: float = 0,
    occlusions: Sequence[tuple[float, float]] = (),
    camera_shake_px: float = 0,
    calibrated: bool = True,
    sigma_rel: float = 0.015,
    vfr: bool = False,
    pose: bool = True,
    seed: int = 0,
    scale_error: float = 0.0,
    lead_s: float = 0.6,
    gap_s: float = 0.5,
    tail_s: float = 0.4,
    size: tuple[int, int] = (720, 1280),
) -> tuple[GhostTrack, SynthTruth]:
    """A GhostTrack as a tracker would deliver it, without rendering pixels.

    occlusions: (start_s, end_s) in media time; those frames become ``predicted`` with coasting error.
    dropout: chance that a frame is lost (x None). scale_error: true relative error put into
    metres_per_pixel (0 = perfect), separate from the declared ``sigma_rel``.
    """
    reps = [reps] if isinstance(reps, SynthRep) else list(reps)
    rng = np.random.default_rng(seed)
    tg, xg, hg, truth_reps = _timeline(reps, lead_s, gap_s, tail_s)
    t = _frame_times(tg[-1], fps, vfr, rng)
    tr = _sample_truth(reps, t, (tg, xg, hg), truth_reps, fps, size, px_per_m)
    n = t.size
    w, ht = size
    ground = min(ht * 0.9, ht / 2 + 0.75 * px_per_m)
    tr.stable_px = np.stack([w / 2 + tr.x * px_per_m, ground - tr.bar_height * px_per_m], 1)
    shake = np.zeros((n, 2))
    if camera_shake_px:
        for k in range(2):
            for f in (0.4, 1.3, 2.7):
                shake[:, k] += np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) / f**0.5
        shake *= camera_shake_px / max(np.abs(shake).max(), 1e-9)
    tr.camera[:, :, 2] = shake
    tr.plate_px = tr.stable_px + shake
    r = PLATE_R_M * px_per_m
    tr.radius_px = np.full((n, 2), r)
    for a, b in occlusions:
        tr.occluded |= (t >= a) & (t <= b)
    lost = rng.random(n) < dropout
    lost[[0, -1]] = False
    meas = tr.stable_px + rng.normal(0, noise_px, (n, 2)) if noise_px else tr.stable_px.copy()
    resid = 0.04 * camera_shake_px
    if resid:
        meas = meas + rng.normal(0, resid, (n, 2))
    sig = np.full(n, np.hypot(max(noise_px, 0.05), resid))
    seen = ~tr.occluded
    if tr.occluded.any() and seen.sum() > 2:  # coasting = bridge from the surrounding observations
        idx = np.arange(n)
        dist = np.array([np.abs(idx[seen] - i).min() for i in idx])
        for k in range(2):
            meas[tr.occluded, k] = np.interp(t[tr.occluded], t[seen], meas[seen, k])
        sig = sig + np.where(tr.occluded, 2.0 * dist**1.2, 0)
    frames = []
    rom_max = max(r_.rom_m for r_ in reps)
    for i in range(n):
        depth = float(np.clip(1 - tr.y[i] / max(rom_max, 1e-6), 0, 1))
        pts = None
        lm = _landmarks(lifter_joints(tr.lift, tr.x[i], tr.bar_height[i], depth))
        lm_px = np.stack([w / 2 + lm[:, 0] * px_per_m, ground - lm[:, 1] * px_per_m], 1) + shake[i]
        tr.pose_px.append(np.column_stack([lm_px, np.ones(33)]))
        if pose:
            noisy = lm_px + rng.normal(0, max(noise_px, 0.01) * 2, lm_px.shape)
            pts = [
                Point2(x=float(p[0]), y=float(p[1]), score=0.9 if q % 2 else 0.6) for q, p in enumerate(noisy)
            ]
        if lost[i]:
            frames.append(GhostFrame(i=i, t=float(t[i]), x=None, y=None, pose=pts))
            continue
        occ = bool(tr.occluded[i])
        cx, cy = map(float, meas[i])
        frames.append(
            GhostFrame(
                i=i,
                t=float(t[i]),
                x=cx + float(shake[i, 0]),
                y=cy + float(shake[i, 1]),
                cx=cx,
                cy=cy,
                sx=r,
                sy=r,
                sigma_px=float(sig[i]),
                score=0.2 if occ else 0.9,
                state=TrackState.predicted if occ else TrackState.detected,
                pose=pts,
            )
        )
    cal = Calibration(
        method="plate_diameter", metres_per_pixel=(1 + scale_error) / px_per_m, sigma_rel=sigma_rel
    )
    if not calibrated:
        cal = Calibration(method="none", plate_diameter_m=None)
    track = GhostTrack(
        video=VideoMeta(width=w, height=ht, fps=fps, duration_s=float(t[-1] + 1 / fps), analysed_fps=fps),
        calibration=cal,
        camera=CameraReport(
            compensated=bool(camera_shake_px),
            max_shift_px=float(np.abs(shake).max()),
            residual_px=resid,
            inlier_ratio=1.0,
            note="synthetic",
        ),
        perspective=PerspectiveReport(corrected=False, method="none", yaw_deg=0.0, note="synthetic"),
        frames=frames,
        coverage=float(np.mean(~tr.occluded & ~lost)),
        bar_model="synthetic",
        pose_model="synthetic" if pose else None,
        runtime_ms_per_frame=0.0,
    )
    return track, tr
