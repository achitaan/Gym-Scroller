"""Where do two reps first differ by more than the measurement can explain?

1. Per channel: delta, its combined 1-sigma, and z = delta / hypot(sigma, floor / 2).
2. An event is a run of one sign with |z| > Z_LO that lasts long enough on the raw clock and somewhere
   exceeds z_hi. z_hi is a Sidak bound over the number of independent looks (record length / noise
   correlation time, times the number of channels), so long clips do not get more false alarms.
3. The threshold crossing is late by construction, so the onset is traced back: a hinge
   b * max(0, t - t0)^p is fitted to delta up to the crossing. The
   posterior over t0 gives the onset and its sigma.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.stats import norm

from second_attempt.contracts import Basis, Measure
from second_attempt.ghost.contracts import ChannelName, SyncMode

from .types import RepView, Side

# Practical floors, in metres / seconds: differences below these are normal rep-to-rep variation
# or too small to coach, even if the tracker could resolve them.
#   vertical 2 cm, horizontal 1.5 cm, elapsed 0.08 s (about 2 frames at 30 fps),
#   velocity 0.06 m/s (typical smallest change of interest in velocity based training),
#   acceleration 0.8 m/s^2 (second derivative of video: only gross differences are credible)
FLOORS_M = {
    ChannelName.vertical: 0.02,
    ChannelName.horizontal: 0.015,
    ChannelName.elapsed: 0.08,
    ChannelName.velocity: 0.06,
    ChannelName.acceleration: 0.8,
}
PLATE_M = 0.45  # floors in plate diameters assume a full-size plate
PX_ROM_M = 0.5  # floors in px assume the reference ROM is about half a metre
NOISE_CORR_S = 0.10  # correlation time of smoothed tracking noise
FALSE_ALARM = 0.02  # nominal family-wise rate per comparison
Z_LO = 1.6
# how a difference starts, delta ~ (t - t0)^p: a change of speed is linear in v, quadratic in its integrals
ONSET_POWERS = {
    ChannelName.vertical: (1, 2),
    ChannelName.horizontal: (1, 2),
    ChannelName.elapsed: (1, 2),
    ChannelName.velocity: (1, 2),
    ChannelName.acceleration: (1,),
}
MIN_RUN_S = 0.10
MIN_RUN_SHARE = 0.05
ROLL_SIGMA = 0.012  # rad (0.7 deg): unknown camera roll between two recordings tilts the path


def floors(unit: str, ref_rom: float) -> dict[ChannelName, float]:
    k = {"m": 1.0, "plate": 1.0 / PLATE_M}.get(unit) or ref_rom / PX_ROM_M
    return {n: f if n == ChannelName.elapsed else f * k for n, f in FLOORS_M.items()}


def channel_unit(name: ChannelName, unit: str) -> str:
    return {"elapsed": "s", "velocity": f"{unit}/s", "acceleration": f"{unit}/s^2"}.get(name.value, unit)


@dataclass
class Channel:
    name: ChannelName
    delta: np.ndarray
    sigma: np.ndarray  # everything
    noise: np.ndarray  # random part only (used for the onset fit)
    floor: float
    syst: list[np.ndarray] = field(default_factory=list)  # parts that move the whole curve together

    @property
    def z(self) -> np.ndarray:
        return self.delta / np.hypot(self.sigma, self.floor / 2)


def passage_sigma(side: Side, extra: np.ndarray | float = 0.0) -> np.ndarray:
    """Timing error of a level crossing: sigma_y / |v|, bounded by the quadratic limit where v -> 0."""
    s = np.hypot(side.sp, extra)
    with np.errstate(divide="ignore", invalid="ignore"):
        linear = s / np.maximum(np.abs(side.v), 1e-9)
        quad = np.sqrt(2 * s / np.maximum(np.abs(side.a), 1e-9))
    return np.minimum(np.minimum(linear, quad), 1.0)


def start_sigma(sub: RepView, refs: list[RepView]) -> float:
    """Extra start-of-lift uncertainty of a comparison, on top of what segmentation reports.

    After a pause the first centimetre is slow, so the marked start can sit 0.1-0.2 s early or late. If the
    reps need different times to leave the start, a boundary error and a hesitation look the same; the
    disagreement is therefore carried as sync uncertainty instead of being reported as a finding.
    """
    return abs(sub.creep() - float(np.median([r.creep() for r in refs])))


def _hyp(*parts: np.ndarray | float) -> np.ndarray:
    return np.sqrt(sum(np.square(p) for p in parts))


def scale_sigma(q_s: np.ndarray, q_r: np.ndarray, sub: RepView, ref: RepView) -> np.ndarray:
    """Scale error is shared inside one recording (only the difference scales), else independent."""
    if sub.s.ref.recording_id == ref.s.ref.recording_id:
        return ref.sigma_rel * np.abs(q_s - q_r)
    return np.hypot(sub.sigma_rel * q_s, ref.sigma_rel * q_r)


def elapsed_origin(view: RepView, phase: np.ndarray | None) -> np.ndarray | float:
    """Elapsed counts from the concentric start; in phase mode from the start of the current phase."""
    if phase is None:
        return view.cs
    spans = view.spans()
    starts = [spans[n][0] if n in spans else np.nan for n in ("eccentric", "pause", "concentric")]
    return np.asarray(starts)[phase]


def pair_channels(
    sub: RepView, ref: RepView, mode: SyncMode, s: Side, r: Side, floor: dict, phase: np.ndarray | None = None
) -> list[Channel]:
    """Channels of subject minus one reference at paired raw times."""
    same = sub.s.ref.recording_id == ref.s.ref.recording_id
    out: list[Channel] = []

    def add(name: ChannelName, delta: np.ndarray, noise: np.ndarray, *syst: np.ndarray | float) -> None:
        parts = [np.broadcast_to(np.asarray(p, float), delta.shape) for p in syst]
        out.append(Channel(name, delta, _hyp(noise, *parts), noise, floor[name], parts))

    extra = start_sigma(sub, [ref]) / np.sqrt(2)
    b_s, b_r = float(np.hypot(sub.boundary, extra)), float(np.hypot(ref.boundary, extra))
    # timing error of the pairing itself, as seen by each rep
    if mode == SyncMode.real_time:
        ts, tr = np.full(len(s.t), b_s), np.full(len(r.t), b_r)
    else:
        # a height borrowed from the other rep's ROM carries the relative scale error of both
        cross = (
            0.0
            if same or (sub.norm == sub.reach and ref.norm == ref.reach)
            else float(np.hypot(sub.sigma_rel, ref.sigma_rel)) * np.abs(s.y)
        )
        grid: float = 0.0
        warp: np.ndarray | float = 0.0
        if mode == SyncMode.phase:
            grid = 0.5 * float(np.hypot(sub.duration, ref.duration)) / 100
            # the warp trades height against speed shape; where it leaves the reps at different heights
            # the pairing itself is ambiguous by that much, which is not a finding about the lifter
            warp = np.abs(s.y / sub.norm - r.y / ref.norm) * ref.norm
        ts = np.hypot(passage_sigma(s, cross), grid)
        tr = np.hypot(passage_sigma(r, warp), grid)

    roll = 0.0 if same else ROLL_SIGMA * np.abs(s.y)
    if mode in (SyncMode.real_time, SyncMode.phase):
        add(
            ChannelName.vertical,
            s.y - r.y,
            np.hypot(s.sp, r.sp),
            s.v * ts,
            r.v * tr,
            scale_sigma(s.y, r.y, sub, ref),
        )
    add(
        ChannelName.horizontal,
        s.x - r.x,
        np.hypot(s.sp, r.sp),
        s.vx * ts,
        r.vx * tr,
        scale_sigma(s.x, r.x, sub, ref),
        roll,
    )
    if mode != SyncMode.real_time:
        es, er = s.t - elapsed_origin(sub, phase), r.t - elapsed_origin(ref, phase)
        jitter = np.hypot(passage_sigma(s), passage_sigma(r))
        add(ChannelName.elapsed, es - er, jitter, np.sqrt(np.maximum(ts**2 + tr**2 - jitter**2, 0)), b_s, b_r)
    add(
        ChannelName.velocity,
        s.v - r.v,
        np.hypot(s.sv, r.sv),
        s.a * ts,
        r.a * tr,
        scale_sigma(s.v, r.v, sub, ref),
    )
    add(
        ChannelName.acceleration,
        s.a - r.a,
        np.hypot(s.sa, r.sa),
        s.jerk * ts,
        r.jerk * tr,
        scale_sigma(s.a, r.a, sub, ref),
    )
    return out


# ---------- detection ----------
@dataclass
class Onset:
    t: float  # raw subject time of the departure
    sigma: float
    k0: int  # run, indices into the arrays handed to detect()
    k1: int
    peak: int
    sustained: float
    confidence: float


def z_threshold(duration_s: float, channels: int) -> float:
    looks = max(1.0, duration_s / NOISE_CORR_S) * channels
    return float(norm.isf((1 - (1 - FALSE_ALARM) ** (1 / looks)) / 2))


def detect(
    t: np.ndarray,
    ch: Channel,
    min_run_s: float,
    z_hi: float,
    observed: np.ndarray | None = None,
    blur: float = 0.0,
    t_ref: np.ndarray | None = None,
) -> Onset | None:
    """First sustained departure in one channel. t: raw subject seconds, increasing.

    NaN breaks a run. Samples interpolated through a short gap (observed False) may lie inside a
    run but can neither open, confirm nor lengthen it.
    t_ref: raw reference seconds at the same samples. Away from real time the two reps spend different
    times in the same stretch (one stalls, the other passes through), so a run lasts as long as the
    slower of them. Otherwise swapping subject and reference could make a difference disappear.
    """
    z = ch.z
    ok = np.isfinite(z) & np.isfinite(t)
    seen = ok if observed is None else ok & observed
    above = ok & (np.abs(z) > Z_LO)
    side = np.where(above, np.sign(np.where(ok, z, 0)), 0)
    edges = np.flatnonzero(np.r_[True, np.diff(side) != 0, True])
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        if side[a] == 0:
            continue
        run = np.arange(a, b)
        live = run[seen[run]]
        if len(live) < 3:
            continue
        gaps = np.diff(t[live])
        steps = np.diff(live)
        sustained = float(gaps[steps == 1].sum())
        if t_ref is not None:
            sustained = max(sustained, float(np.nansum(np.diff(t_ref[live])[steps == 1])))
        strong = live[np.abs(z[live]) > z_hi]
        if sustained < min_run_s or len(strong) < 2:
            continue
        peak = int(live[np.argmax(np.abs(ch.delta[live]))])
        if abs(ch.delta[peak]) < ch.floor:
            continue
        t0, st = _trace_back(t, ch, ok, int(live[0]), int(strong[0]), blur)
        zq = float(np.quantile(np.abs(z[live]), 0.75))
        conf = float(np.clip(1 - np.exp(-0.5 * max(zq - Z_LO, 0) ** 2), 0, 1)) * len(live) / len(run)
        return Onset(t0, st, a, b - 1, peak, sustained, float(np.clip(conf, 0.05, 0.99)))
    return None


def _soft_hinge(u: np.ndarray, b: float, p: int) -> np.ndarray:
    """max(0, u)^p blurred by a Gaussian of width b, which is what the motion smoother does to a kink."""
    if b < 1e-4:
        return np.maximum(0, u) ** p
    cdf, pdf = norm.cdf(u / b), norm.pdf(u / b)
    return u * cdf + b * pdf if p == 1 else (u**2 + b**2) * cdf + u * b * pdf


def _trace_back(
    t: np.ndarray, ch: Channel, ok: np.ndarray, first: int, strong: int, blur: float = 0.0
) -> tuple[float, float]:
    # window: unbroken data before the run (at most 1 s) to the confirmed crossing; later
    # samples only show how the difference levels off, which would drag a hinge to the left
    bad = np.flatnonzero(~ok[:first])
    lo = int(bad[-1]) + 1 if len(bad) else 0
    lo = max(lo, int(np.searchsorted(t, t[first] - 1.0)))
    w = np.arange(lo, strong + 1)
    w = w[ok[w]]
    dt = float(np.median(np.diff(t[w]))) if len(w) > 1 else 0.03
    if len(w) < 5:
        return float(t[first]), max(dt, 0.05)
    tw, d = t[w], ch.delta[w]
    s = np.hypot(ch.noise[w], ch.floor / 8)
    share = min(1.0, dt / NOISE_CORR_S)  # neighbouring samples share their noise
    # GLS: independent noise plus fully correlated systematic curves (sync offset, scale, camera roll),
    # so a 1.5 % scale error that grows with height is not mistaken for an early departure
    cov = np.diag(s**2 / share)
    for u in ch.syst:
        q = np.nan_to_num(u[w])
        cov += np.outer(q, q)
    inv = np.linalg.inv(cov)
    cand = np.linspace(tw[0], t[strong], 80)
    way = np.sign(ch.delta[strong])
    logp = []
    for p in ONSET_POWERS[ch.name]:
        h = _soft_hinge(tw[None, :] - cand[:, None], blur, p)
        hi_ = h @ inv
        s11, b1 = (hi_ * h).sum(1), hi_ @ d
        gain = np.divide(b1**2, s11, out=np.zeros_like(b1), where=s11 > 0)
        logp.append(np.where((s11 > 0) & (b1 * way > 0), 0.5 * gain, -np.inf))
    lp = np.array(logp)
    if not np.isfinite(lp).any():
        return float(t[first]), max(dt, 0.05)
    p = np.exp(lp - lp[np.isfinite(lp)].max()).sum(0)
    p /= p.sum()
    mean = float(p @ cand)
    sd = float(np.sqrt(p @ (cand - mean) ** 2))
    return min(mean, float(t[strong])), float(np.hypot(sd, dt / 2))


def as_measure(
    value: float, unit: str, sigma: float, confidence: float, basis: Basis = Basis.measured
) -> Measure:
    if not np.isfinite(value):
        return Measure.missing(unit, "Not observed at this point of the rep.")
    return Measure(
        value=float(value),
        unit=unit,
        sigma=float(sigma) if np.isfinite(sigma) else None,
        confidence=float(np.clip(confidence, 0, 1)),
        basis=basis,
    )
