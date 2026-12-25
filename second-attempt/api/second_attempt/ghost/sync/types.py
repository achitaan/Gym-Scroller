"""RepSlice (input) and RepView (one rep as numpy, in the common unit, on its raw clock)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from second_attempt.contracts import Lift, RepOutcome
from second_attempt.ghost.contracts import GhostRep, GhostTrack, MotionSeries, RepRef


class GhostCompareError(ValueError):
    """The comparison is impossible. ``message`` is shown to the user and says what to do."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RepSlice:
    ref: RepRef
    label: str
    lift: Lift
    load_kg: float | None
    track: GhostTrack
    motion: MotionSeries
    rep: GhostRep


def sample(motion: MotionSeries, t_raw: np.ndarray, channel: str) -> np.ndarray:
    """The one and only way sync code reads kinematics: a lookup at raw media time."""
    from second_attempt.ghost.motion import sample as motion_sample

    return np.asarray(motion_sample(motion, np.asarray(t_raw, float), channel), float)


@dataclass
class Side:
    """Kinematics of one rep at given raw times. NaN = not reached or not observed."""

    t: np.ndarray
    x: np.ndarray  # relative to concentric start
    y: np.ndarray
    vx: np.ndarray
    v: np.ndarray
    a: np.ndarray
    jerk: np.ndarray  # size only, used to turn timing error into acceleration error
    sp: np.ndarray  # random sigma incl. the origin sample
    sv: np.ndarray
    sa: np.ndarray
    observed: np.ndarray  # False inside interpolated gaps, however short


@dataclass
class RepView:
    s: RepSlice
    factor: float  # native unit -> common unit
    flip: bool = False
    norm: float = field(init=False)  # length that maps to height 1
    stopped: bool = field(init=False)  # the bar never reached lockout: height 1 is borrowed

    def __post_init__(self) -> None:
        m, r = self.s.motion, self.s.rep
        self.cs, self.ce = r.concentric.start_s, r.concentric.end_s
        self.start, self.end = min(r.start_s, self.cs), max(r.end_s, self.ce)
        self.sign = -1.0 if self.flip else 1.0
        self.tt = np.asarray(m.t, float)
        self.yy = np.asarray(m.y, float) * self.factor
        self.obs = np.asarray(m.observed, float)
        if len(self.tt) < 5 or self.ce <= self.cs or self.cs >= self.tt[-1] or self.ce <= self.tt[0]:
            raise GhostCompareError(
                "no_motion",
                f"{self.s.label}: the lifting phase of this rep has no usable bar track. "
                "Click the bar in a few frames or adjust the rep boundaries.",
            )
        self.x0 = float(np.interp(self.cs, self.tt, m.x)) * self.factor
        self.y0 = float(np.interp(self.cs, self.tt, self.yy))
        self.sp0 = float(np.interp(self.cs, self.tt, m.sigma_pos)) * self.factor
        self.sigma_rel = m.scale.sigma_rel
        self.boundary = max(r.boundary_sigma_s, 1e-4)
        jerk = np.gradient(np.asarray(m.ay, float) * self.factor, self.tt)  # raw clock
        self.jerk = np.abs(jerk)
        # width of the smoothing kernel, read off its own noise gain: for a Gaussian kernel of width b,
        # sigma_v / sigma_pos = 1 / (sqrt(2) b)
        ratio = np.asarray(m.sigma_pos, float) / np.maximum(np.asarray(m.sigma_v, float), 1e-12)
        self.blur = float(np.clip(np.median(ratio) / np.sqrt(2), 0.0, 0.15))
        # monotone height envelope of the concentric
        inside = (self.tt > self.cs) & (self.tt < self.ce)
        self.ct = np.r_[self.cs, self.tt[inside], self.ce]
        cy = np.interp(self.ct, self.tt, self.yy) - self.y0
        top = int(np.argmax(cy))
        self.reach = float(cy[top])  # height actually gained
        self.t_peak = float(self.ct[top])
        if self.reach <= 0:
            raise GhostCompareError(
                "no_rom",
                f"{self.s.label}: the bar never rises in the marked lifting phase. Check the rep boundaries.",
            )
        self.ct, self.cy = self.ct[: top + 1], cy[: top + 1]
        self.env = np.maximum.accumulate(self.cy)
        self.norm = self.reach
        self.stopped = r.outcome == RepOutcome.failed

    @property
    def completed(self) -> bool:
        return not self.stopped

    @property
    def duration(self) -> float:
        return self.ce - self.cs

    def creep(self) -> float:
        """Seconds from the marked start until the bar has clearly left it (2 % of the lift, ~1 cm)."""
        return float(self.time_at_height(np.array([0.02]))[0]) - self.cs

    def spans(self) -> dict[str, tuple[float, float]]:
        r = self.s.rep
        out: dict[str, tuple[float, float]] = {}
        if r.eccentric is not None and r.eccentric.end_s - r.eccentric.start_s > 0.05:
            out["eccentric"] = (r.eccentric.start_s, r.eccentric.end_s)
        if r.pause is not None and r.pause.end_s - r.pause.start_s > 0.02:
            out["pause"] = (r.pause.start_s, r.pause.end_s)
        out["concentric"] = (self.cs, self.ce if self.completed else self.t_peak)
        return out

    def time_at_height(self, h: np.ndarray) -> np.ndarray:
        """First passage of normalised height h; NaN when the bar never gets there."""
        return first_passage(self.ct, self.cy, np.asarray(h, float) * self.norm)

    def height_at_time(self, t: np.ndarray) -> np.ndarray:
        """Monotone (running best) height; holds its maximum after the peak."""
        return np.interp(t, self.ct, self.env) / self.norm

    def at(self, t: np.ndarray) -> Side:
        t = np.asarray(t, float)
        tol = 1e-6
        ok = np.isfinite(t) & (t >= self.start - tol) & (t <= self.end + tol)
        q = np.where(ok, np.clip(t, self.tt[0], self.tt[-1]), self.tt[0])
        ok &= np.abs(q - np.where(np.isfinite(t), t, q)) <= tol
        m, f = self.s.motion, self.factor

        def get(ch: str, k: float = 1.0) -> np.ndarray:
            return np.where(ok, sample(m, q, ch) * k, np.nan)

        y = get("y", f) - self.y0
        seen = ok & np.isfinite(y) & (np.interp(q, self.tt, self.obs) > 0.49)
        return Side(
            t=np.where(np.isfinite(y), t, np.nan),
            y=y,
            x=(get("x", f) - self.x0) * self.sign,
            vx=get("vx", f) * self.sign,
            v=get("vy", f),
            a=get("ay", f),
            jerk=np.where(ok, np.interp(q, self.tt, self.jerk), np.nan),
            sp=np.hypot(get("sigma_pos", f), self.sp0),
            sv=get("sigma_v", f),
            sa=get("sigma_a", f),
            observed=seen,
        )


def first_passage(t: np.ndarray, y: np.ndarray, level: np.ndarray) -> np.ndarray:
    """Earliest time y reaches each level. Small reversals never produce a second crossing."""
    env = np.maximum.accumulate(y)
    level = np.asarray(level, float)
    tol = 1e-9 * max(1.0, abs(float(env[-1])))
    ok = np.isfinite(level) & (level <= env[-1] + tol)
    lv = np.clip(np.where(ok, level, env[0]), env[0], env[-1])
    j = np.searchsorted(env, lv, side="left")
    i = np.maximum(j - 1, 0)
    dy = y[j] - y[i]
    frac = np.divide(lv - y[i], dy, out=np.ones_like(lv), where=dy > 0)
    return np.where(ok, t[i] + np.clip(frac, 0, 1) * (t[j] - t[i]), np.nan)
