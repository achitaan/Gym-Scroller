"""Rep segmentation, phase boundaries, outcome, per-rep measures and the sticking region.

Carried over from backend/src/calculation_service.py, in spirit only:
* velocity islands with a threshold relative to the peak -> here with hysteresis on height and a noise term;
* ROM versus a baseline as a failure cue -> here versus the rep's own descent or the set's typical ROM;
* sticking region = first velocity peak then minimum -> here only when the dip beats the velocity noise.
Not carried over: random placeholders, per-process ROM baselines, resampling to a normalised clock.

Everything works on a dense evaluation of the smoothed state on the RAW clock (cubic Hermite in y/v and v/a),
so boundaries are sub-frame. Nothing is differentiated here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from second_attempt.contracts import Basis, Lift, Measure, PhaseSpan, RepOutcome
from second_attempt.ghost.contracts import Corrections, GhostRep, GhostTrack, MotionSeries, StickingRegion
from second_attempt.ghost.motion.series import MAX_GAP_S, gaps, observed_position

_PLATE_M = 0.45                     # only to turn metre-based priors into plate units; never reported
_MIN_ROM_M = {Lift.squat: 0.12, Lift.bench: 0.08, Lift.deadlift: 0.12}
_MIN_ROM_FRAME = 0.03               # px mode: share of the frame height
_STEP_S = 0.005
_MIN_PAUSE_S = 0.12                 # shorter turnarounds are touch-and-go
_PAUSE_SIGMAS = 2.5                 # a pause must also beat its own uncertainty by this much
_G = 9.81
_DIP_SIGMAS = 2.5                   # a sticking region must beat the velocity noise by this much
_COMPLETE_FRAC = 0.88               # share of the reference ROM that counts as lockout
_FAIL_FRAC = 0.75


@dataclass
class _Dense:
    """Smoothed state on a fine raw-time grid plus clip-level scales."""
    t: np.ndarray
    y: np.ndarray
    v: np.ndarray
    sv: np.ndarray
    metres: float | None            # metres per unit for priors, None in px mode
    noise_p: float
    noise_v: float
    min_rom: float
    frame_dt: float
    raw_t: np.ndarray               # observed frames only, unsmoothed
    raw_y: np.ndarray
    raw_noise: float                # 1-sigma of raw_y


def _hermite(tq, t, f, d):
    k = np.clip(np.searchsorted(t, tq, side="right") - 1, 0, len(t) - 2)
    h = t[k + 1] - t[k]
    u = (tq - t[k]) / h
    return ((1 + 2 * u) * (1 - u) ** 2 * f[k] + u * (1 - u) ** 2 * h * d[k]
            + u * u * (3 - 2 * u) * f[k + 1] + u * u * (u - 1) * h * d[k + 1])


def _raw(track: GhostTrack, m: MotionSeries) -> tuple[np.ndarray, np.ndarray, float]:
    """Unsmoothed heights of the observed frames, in the units and origin of the motion series."""
    by_i = dict(zip(m.i, range(len(m.i)), strict=True))
    rows = [(by_i[f.i], p[1]) for f in track.frames
            if f.i in by_i and m.observed[by_i[f.i]] and (p := observed_position(f)) is not None]
    if not rows:
        return np.empty(0), np.empty(0), 1.0
    k = np.array([a for a, _ in rows])
    y = -np.array([b for _, b in rows]) * m.scale.per_px
    e = y - np.asarray(m.y)[k]
    y = y - np.median(e)
    # The smoother follows part of the noise, so residual spread alone is slightly too small.
    spread = 1.4826 * float(np.median(np.abs(e - np.median(e))))
    var = spread**2 + float(np.median(np.asarray(m.sigma_pos)[k])) ** 2
    return np.asarray(m.t)[k], y, max(math.sqrt(var), 1e-9)


def _dense(track: GhostTrack, m: MotionSeries, lift: Lift) -> _Dense | None:
    if len(m.t) < 5 or m.t[-1] - m.t[0] < 0.3:
        return None
    t, y, vy = np.asarray(m.t), np.asarray(m.y), np.asarray(m.vy)
    seen = np.asarray(m.observed, bool)
    tq = np.linspace(t[0], t[-1], int(math.ceil((t[-1] - t[0]) / _STEP_S)) + 1)
    noise_p = float(np.median(np.asarray(m.sigma_pos)[seen]))
    metres = {"m": 1.0, "plate": _PLATE_M, "px": None}[m.scale.unit]
    floor = _MIN_ROM_M[lift] / metres if metres else _MIN_ROM_FRAME * track.video.height * m.scale.per_px
    raw_t, raw_y, raw_noise = _raw(track, m)
    return _Dense(raw_t=raw_t, raw_y=raw_y, raw_noise=raw_noise, t=tq,
                  y=_hermite(tq, t, y, vy), v=_hermite(tq, t, vy, np.asarray(m.ay)),
                  sv=np.interp(tq, t, m.sigma_v), metres=metres, noise_p=noise_p,
                  noise_v=float(np.median(np.asarray(m.sigma_v)[seen])),
                  min_rom=max(floor, 12 * noise_p), frame_dt=float(np.median(np.diff(t))))


def _pivots(y: np.ndarray, delta: float) -> list[tuple[int, int]]:
    """Zigzag turning points: (index, +1 high / -1 low), alternating, each swing >= delta. Ends included."""
    lo = hi = 0
    direction = 0
    out: list[tuple[int, int]] = []
    for k in range(1, len(y)):
        if y[k] > y[hi]:
            hi = k
        if y[k] < y[lo]:
            lo = k
        if direction >= 0 and y[hi] - y[k] >= delta:
            if direction == 0 and lo < hi and y[hi] - y[lo] >= delta:
                out.append((lo, -1))
            out.append((hi, 1))
            direction, lo = -1, k
        elif direction <= 0 and y[k] - y[lo] >= delta:
            if direction == 0 and hi < lo and y[hi] - y[lo] >= delta:
                out.append((hi, 1))
            out.append((lo, -1))
            direction, hi = 1, k
    if direction > 0:
        out.append((hi, 1))
    elif direction < 0:
        out.append((lo, -1))
    return out


# ---------- boundaries ----------
def _threshold(d: _Dense, peak: float) -> float:
    floor = 0.02 / d.metres if d.metres else 0.0
    return min(max(3 * d.noise_v, 0.05 * peak, floor), 0.4 * peak)


def _cross(d: _Dense, k: int, step: int, sign: int, level: float, stop: int) -> int | None:
    """First index from k in direction step where sign*v < level; None when stop is reached first."""
    while k != stop:
        if sign * d.v[k] < level:
            return k
        k += step
    return None


def _edge(d: _Dense, k: int, step: int, sign: int, stop: int) -> tuple[float, float]:
    """Time and 1-sigma where the movement containing k begins (step -1) or ends (step +1).

    A plain threshold crossing is late, because movements start gently. Two crossings of the speed curve
    are extrapolated to zero assuming speed ~ time^2 near rest, but never past a real zero crossing.
    """
    peak = float(np.max(sign * d.v[min(k, stop):max(k, stop) + 1]))
    peak = max(peak, 1e-9)
    thr = _threshold(d, peak)
    i1 = _cross(d, k, step, sign, thr, stop)
    if i1 is None:
        return float(d.t[stop]), 0.25                       # movement runs into the end of the window
    high = min(4 * thr, 0.6 * peak)
    i2 = i1
    while i2 != k and sign * d.v[i2] < high:
        i2 -= step
    ratio = math.sqrt(max(sign * d.v[i2], thr * 1.05) / thr)
    extra = min(abs(d.t[i1] - d.t[i2]) / (ratio - 1), 0.2) if i2 != i1 else 0.0
    t0 = d.t[i1] + step * extra
    zero = _cross(d, i1, step, sign, 0.0, stop)
    if zero is not None:
        t0 = min(t0, d.t[zero]) if step > 0 else max(t0, d.t[zero])
    t0 = float(np.clip(t0, d.t[0], d.t[-1]))
    slope = abs(d.v[i1] - d.v[i2]) / max(abs(d.t[i1] - d.t[i2]), _STEP_S)
    jitter = d.sv[i1] / slope if slope > 0 else 0.25
    model = abs(t0 - d.t[i1]) / 2                           # true onset shape is unknown
    return t0, float(min(math.sqrt(1.5 * jitter**2 + model**2 + d.frame_dt**2 / 12), 0.5))


# Displacement ~ time^p after rest: p = 2 is a sudden constant force, p = 3 a minimum-jerk start. The prior is
# flat on purpose: favouring small p helps abrupt starts but puts gentle ones about 50 ms late.
_POWERS = np.array([1.25, 1.5, 1.75, 2.0, 2.5, 3.0])
_POWER_PRIOR = np.full(len(_POWERS), 1 / len(_POWERS))


def _turnaround(d: _Dense, a: int, b: int, rise: float
                ) -> tuple[float, float, float, float, float] | None:
    """(end of lowering, sigma, start of drive, sigma, sigma of the pause) from ONE fit of the raw heights.

    y = y0 + c1 (t1 - t)^p1 + c2 (t - t2)^p2 with t1 <= t2. Fitting both sides together keeps a short pause
    that smoothing has already merged into one curved turnaround. ``a``..``b``: dense range holding the
    bottom. None when too few frames were seen.
    """
    low = a + int(np.argmin(d.y[a:b + 1]))
    level = d.y[low] + max(0.06 * rise, 6 * d.raw_noise)
    i = low
    while i > 0 and d.t[low] - d.t[i] < 4 and d.y[i] < level:
        i -= 1
    j = low
    while j < len(d.t) - 1 and d.t[j] - d.t[low] < 4 and d.y[j] < level:
        j += 1
    use = (d.raw_t >= d.t[i]) & (d.raw_t <= d.t[j])
    if use.sum() < 8:
        return None
    t, z = d.raw_t[use], d.raw_y[use]
    if np.diff(t).max() > MAX_GAP_S:
        return None
    z = z - z.mean()
    grid = np.linspace(t[0] + d.frame_dt, t[-1] - d.frame_dt, int(np.clip((t[-1] - t[0]) / 0.01, 20, 90)))
    dt = t[None, None, :] - grid[None, :, None]
    pw = _POWERS[:, None, None]
    down = (np.maximum(-dt, 0) ** pw).reshape(-1, len(t))
    up = (np.maximum(dt, 0) ** pw).reshape(-1, len(t))
    down, up = down - down.mean(axis=1, keepdims=True), up - up.mean(axis=1, keepdims=True)
    daa, dbb = (down**2).sum(axis=1)[:, None], (up**2).sum(axis=1)[None, :]
    dab, za, zb = down @ up.T, (down @ z)[:, None], (up @ z)[None, :]
    det = daa * dbb - dab**2
    ok = det > 1e-9 * daa * dbb
    det = np.where(ok, det, 1.0)
    c1, c2 = (za * dbb - zb * dab) / det, (zb * daa - za * dab) / det
    rss = (z @ z) - c1 * za - c2 * zb
    k = len(grid)
    t1 = np.tile(grid, len(_POWERS))[:, None]
    t2 = np.tile(grid, len(_POWERS))[None, :]
    ok &= (c1 > 0) & (c2 > 0) & (t1 <= t2 + 1e-9)
    if not ok.any():
        return None
    rss = np.where(ok, rss, np.inf)
    best = float(rss.min())
    noise = max(d.raw_noise**2, best / max(len(z) - 5, 1))
    prior = np.repeat(_POWER_PRIOR, k)
    w = np.exp(-0.5 * (rss - best) / noise) * prior[:, None] * prior[None, :]
    w /= w.sum()
    m1, m2 = float((w * t1).sum()), float((w * t2).sum())
    extra = (d.frame_dt / 4) ** 2
    s1 = math.sqrt(float((w * (t1 - m1) ** 2).sum()) + extra)
    s2 = math.sqrt(float((w * (t2 - m2) ** 2).sum()) + extra)
    sp = math.sqrt(float((w * (t2 - t1 - m2 + m1) ** 2).sum()) + 2 * extra)
    return m1, s1, m2, s2, sp


def _refine(d: _Dense, est: tuple[float, float], side: int, sign: int, rise: float
            ) -> tuple[float, float]:
    """Refit a rest/motion boundary on the raw, unsmoothed positions.

    The smoother rounds off an abrupt start, which moves any threshold on its velocity early. Here the raw
    heights are fitted with rest up to t0 and displacement ~ (t - t0)^p after it. t0 and the unknown shape p
    are averaged over their posterior, so sigma includes not knowing how abruptly the bar moved.
    side: +1 motion follows the boundary, -1 it precedes. sign: +1 when the bar moves up away from it in
    the ``side`` direction. Returns ``est`` unchanged when there is no rest to fit.
    """
    i0 = _idx(d, est[0])
    thr = _threshold(d, max(float(np.max(np.abs(d.v))), 1e-9)) * 2
    i = i0
    while 0 < i < len(d.t) - 1 and abs(d.t[i] - est[0]) < 0.4 and abs(d.v[i]) < thr:
        i -= side
    rest = d.t[i]
    if side * (est[0] - rest) < 0.03:
        return est
    level = max(0.06 * rise, 6 * d.raw_noise)
    j = i0
    while 0 < j < len(d.t) - 1 and abs(d.t[j] - est[0]) < 0.8 and sign * (d.y[j] - d.y[i0]) < level:
        j += side
    lo, hi = sorted((float(rest), float(d.t[j])))
    use = (d.raw_t >= lo) & (d.raw_t <= hi)
    if use.sum() < 7:
        return est
    u, z = side * d.raw_t[use], sign * d.raw_y[use]
    grid = np.arange(u.min(), u.max() - 2 * d.frame_dt, _STEP_S)
    if len(grid) < 3:
        return est
    x = np.maximum(u[None, None, :] - grid[None, :, None], 0) ** _POWERS[:, None, None]
    xc = x - x.mean(axis=2, keepdims=True)
    zc = z - z.mean()
    gain = np.maximum((xc * zc).sum(axis=2) / np.maximum((xc**2).sum(axis=2), 1e-30), 0)
    rss = ((zc - gain[..., None] * xc) ** 2).sum(axis=2)
    noise = max(d.raw_noise**2, float(rss.min()) / (len(z) - 2))
    w = np.exp(-0.5 * (rss - rss.min()) / noise)
    w = (_POWER_PRIOR @ w) / (_POWER_PRIOR @ w).sum()
    t0 = float(w @ grid)
    sd = math.sqrt(float(w @ (grid - t0) ** 2) + (d.frame_dt / 4) ** 2)
    return side * t0, sd


def _idx(d: _Dense, t: float) -> int:
    return int(np.clip(round((t - d.t[0]) / (d.t[1] - d.t[0])), 0, len(d.t) - 1))


def _descent(d: _Dense, hi: int, lo: int, mid: float) -> tuple[float, float, float, float]:
    """(start, sigma, end, sigma) of the main downward movement between a high and a low pivot.

    Anchored on the mid-height crossing, so an unrack or a walkout before the descent is excluded. A short
    hesitation (< 0.3 s) on the way down is bridged.
    """
    k = lo - int(np.argmax(d.y[lo:hi:-1] > mid)) if lo > hi else lo
    k = _fastest(d, k, -1, hi, lo)
    start, s0 = _edge(d, k, -1, -1, hi)
    thr = _threshold(d, max(-d.v[k], 1e-9))
    for _ in range(3):
        i = _idx(d, start)
        j = max(hi, i - int(0.3 / _STEP_S))
        early = np.flatnonzero(d.v[j:i] < -2 * thr)
        rest = d.y[i] < d.y[hi] - 0.15 * (d.y[hi] - d.y[lo])
        if not rest or not len(early):
            break
        nxt, s0 = _edge(d, j + int(early[-1]), -1, -1, hi)
        if nxt >= start - _STEP_S:
            break
        start = nxt
    end, s1 = _edge(d, k, 1, -1, lo)
    # A stall on the way down is not the bottom.
    band = d.y[lo] + 0.08 * (d.y[hi] - d.y[lo])
    if d.y[_idx(d, end)] > band:
        j = lo - int(np.argmax(d.y[lo:hi:-1] > band))
        end, s1 = _edge(d, j, 1, -1, lo) if d.v[j] < 0 else (float(d.t[lo]), 0.1)
    return start, s0, end, s1


def _fastest(d: _Dense, k: int, sign: int, a: int, b: int) -> int:
    """Move k to the fastest point within 0.3 s, so edge walks start above threshold."""
    w = int(0.3 / _STEP_S)
    p, q = max(a, k - w), min(b, k + w) + 1
    return p + int(np.argmax(sign * d.v[p:q]))


def _ascent_start(d: _Dense, lo: int, hi: int, rom: float) -> tuple[float, float]:
    """Start of the drive: where the bar leaves the bottom band for good, walked back to rest."""
    band = d.y[lo] + max(0.06 * rom, 5 * d.noise_p)
    # Last visit to the bottom band before half height: a bounce or slack pull before the drive is excluded.
    half = lo + max(int(np.argmax(d.y[lo:hi + 1] >= d.y[lo] + 0.5 * rom)), 1)
    j = lo + int(np.flatnonzero(d.y[lo:half + 1] <= band)[-1])
    k = min(hi, j + int(0.1 / _STEP_S))
    k = j + int(np.argmax(d.v[j:k + 1]))
    if d.v[k] <= 0:
        return float(d.t[lo]), 0.2
    # Threshold from the whole drive, not only from its first instants.
    return _edge(d, k, -1, 1, max(lo - int(0.05 / _STEP_S), 0))


def _ascent_end(d: _Dense, k0: int, hi: int, level: float) -> tuple[float, float]:
    """First rest at or above ``level``; the pivot itself when the bar never settles before it."""
    k = k0 + int(np.argmax(d.y[k0:hi + 1] >= level))
    if d.y[k] < level:
        return float(d.t[hi]), 0.05
    k = _fastest(d, k, 1, k0, k) if d.v[k] <= 0 else k
    peak = float(np.max(d.v[k0:hi + 1]))
    thr = _threshold(d, max(peak, 1e-9))
    if d.v[k] < thr:                                        # grinding into lockout: already nearly at rest
        while k < hi and d.v[k] > 0.3 * thr:
            k += 1
        return float(d.t[k]), 0.08
    return _edge(d, k, 1, 1, hi)


# ---------- candidate reps ----------
@dataclass
class _Cand:
    con: tuple[float, float]
    s_con: float
    ecc: tuple[float, float] | None
    reference_rom: float | None     # own descent, or None
    reversed_: bool                 # bar came back down by most of its rise
    clipped: bool = False           # recording starts or ends inside the rep
    stalled: bool = False
    dropped: bool = False
    s_end: float = 0.05
    paused: bool = False            # False with a gap before the drive: too short to call a pause


def _typical(d: _Dense, sign: int) -> float | None:
    """Typical full swing in the given direction: median of the swings at least half as big as the largest."""
    rng = float(np.ptp(d.y))
    if rng < d.min_rom:
        return None
    p = _pivots(d.y, max(0.12 * rng, 0.5 * d.min_rom))
    sw = [sign * (d.y[b] - d.y[a]) for (a, _), (b, _) in zip(p[:-1], p[1:], strict=True)]
    sw = np.array([s for s in sw if s > 0])
    if not len(sw) or sw.max() < d.min_rom:
        return None
    return float(np.median(sw[sw >= 0.5 * sw.max()]))


def _first_attempt(d: _Dense, a: int, b: int, rom: float, lock: float) -> tuple[int, int, bool]:
    """(bottom, top, reversed) of the first real attempt in [a, b] after a descent.

    A dip smaller than 60 % of the rise is a hitch and stays in the rep. A small bounce at the bottom that
    returns is not an attempt when a real one follows.
    """
    y = d.y
    fine = _pivots(y[a:b + 1], max(0.05 * rom, 8 * d.noise_p))
    fine = [(a + i, s) for i, s in fine]
    # Deepest-first is wrong when a failed bar settles lower on the pins, so walk in time order.
    lows = [i for i, s in fine if s < 0 and y[i] <= y[a:b + 1].min() + 0.3 * rom]
    base = a + int(np.argmin(y[a:b + 1]))
    if not lows:
        return base, b, False
    bottom = lows[0]
    top, best = None, None
    for i, s in fine:
        if i <= bottom:
            continue
        if s > 0:
            top = i if top is None or y[i] > y[top] else top
            continue
        if top is None:
            continue
        rise, back = y[top] - y[bottom], y[top] - y[i]
        if y[top] >= lock - 0.12 * rom:
            return bottom, top, True
        if back >= 0.6 * rise:
            if rise >= 0.2 * rom:
                return bottom, top, True
            if best is None or rise > best[1]:
                best = (bottom, rise, top)
            bottom, top = i, None                           # bounce: start over from the new low
        elif y[i] < y[bottom]:
            bottom, top = i, None
    if top is None and best is not None:
        return best[0], best[2], True                       # only ever a small push: a failed attempt
    if top is None:
        return bottom, bottom + int(np.argmax(y[bottom:b + 1])), False
    return bottom, top, False


def _eccentric_first(d: _Dense) -> list[_Cand]:
    rom = _typical(d, -1)
    if rom is None:
        return []
    piv = _pivots(d.y, 0.5 * rom)
    out: list[_Cand] = []
    lock: float | None = None
    for n, (hi, s) in enumerate(piv):
        if s < 0:
            if n == 0 and len(piv) > 1 and d.y[0] < d.y[hi] + 0.15 * rom and hi < 0.5 / _STEP_S:
                top = piv[1][0]                             # recording starts at the bottom of a rep
                if d.y[top] - d.y[hi] >= 0.7 * rom:
                    c0, s0 = _ascent_start(d, hi, top, rom)
                    c1, se = _ascent_end(d, _idx(d, c0), top, d.y[top] - 0.08 * rom)
                    out.append(_Cand((c0, c1), s0, None, None, False, clipped=True, s_end=se))
            continue
        if n + 1 >= len(piv):
            break
        lo = piv[n + 1][0]
        if lock is not None and out and out[-1].reversed_ and d.y[hi] < lock - 0.25 * rom:
            continue                                        # falling back after a failed attempt
        e0, _, e1, _ = _descent(d, hi, lo, 0.5 * (d.y[hi] + d.y[lo]))
        i0 = _idx(d, e0)
        clipped = i0 <= 2 and d.v[0] < 0 and -d.v[0] > 3 * d.sv[0]
        ref = d.y[i0] - d.y[lo]
        if clipped and lock is not None:
            ref = max(ref, lock - d.y[lo])
        if ref < 0.5 * rom or ref < d.min_rom:
            continue
        here = d.y[lo] + ref
        # Window: from passing 70 % of the depth to the next high pivot or the end of the clip.
        a = i0 + int(np.argmax(d.y[i0:lo + 1] <= here - 0.7 * ref))
        b = piv[n + 2][0] if n + 2 < len(piv) else len(d.t) - 1
        bottom, top, rev = _first_attempt(d, a, b, ref, here)
        rise = d.y[top] - d.y[bottom]
        # _descent measured to the lowest point; a failed bar may settle lower later, so redo to this bottom.
        if bottom != lo:
            _, _, e1, _ = _descent(d, hi, bottom, 0.5 * (d.y[hi] + d.y[bottom]))
        truncated = b == len(d.t) - 1 and d.t[-1] - d.t[top] < 0.15
        if rise < max(0.05 * ref, 6 * d.noise_p):           # went down and never came up
            fell_back = bool(out) and out[-1].reversed_ and d.y[hi] < lock - 0.12 * rom
            if fell_back or d.t[-1] - d.t[bottom] < 0.3:    # or the recording stops at the bottom
                continue
            out.append(_Cand((e1, float(d.t[-1])), 0.3, (e0, e1), ref, False, clipped,
                             stalled=True, s_end=0.3))
            lock = here
            continue
        c0, sc = _ascent_start(d, bottom, top, rise)
        level = here - 0.08 * ref if d.y[top] >= here - 0.08 * ref else d.y[top] - 0.03 * rise
        c1, se = _ascent_end(d, _idx(d, c0), top, level)
        if d.y[top] < here - 0.12 * ref:
            after = d.y[top:b + 1]
            nxt = d.y[top:min(len(d.y), top + int(3 / _STEP_S))]
            rev = rev or bool(len(after) and d.y[top] - nxt.min() > 0.25 * rise)
        still = d.t[b] - c1 > 0.5
        both = _turnaround(d, *sorted((_idx(d, e1), _idx(d, c0))), ref)
        s_pause = 0.05
        if both is not None:
            e1, _, c0, sc, s_pause = both
        e0, _ = _refine(d, (e0, 0.0), 1, -1, ref) if not clipped else (e0, 0.0)
        c1, se = _refine(d, (c1, se), -1, -1, ref) if d.y[top] >= level else (c1, se)
        paused = c0 - e1 >= max(_MIN_PAUSE_S, _PAUSE_SIGMAS * s_pause)
        if c0 - e1 < _MIN_PAUSE_S:                          # touch-and-go: one instant, the turnaround
            sc = math.hypot(sc, 0.5 * (c0 - e1))
            e1 = c0 = 0.5 * (c0 + e1)
        out.append(_Cand((c0, max(c1, c0 + _STEP_S)), sc, (e0, e1), ref, rev and rise < 0.88 * ref,
                         clipped or (truncated and rise < _COMPLETE_FRAC * ref and d.v[-1] > 3 * d.sv[-1]),
                         stalled=still and rise < _COMPLETE_FRAC * ref, s_end=se, paused=paused))
        lock = here
    return out


def _concentric_first(d: _Dense) -> list[_Cand]:
    rom = _typical(d, 1)
    if rom is None:
        return []
    # Level 0.2 ROM catches partial pulls; hitches are smaller dips relative to the height reached.
    piv = _pivots(d.y, max(0.2 * rom, 0.5 * d.min_rom, 8 * d.noise_p))
    legs = _merge_hitches(d, piv)
    out: list[_Cand] = []
    for n, (lo, hi) in enumerate(legs):
        rise = d.y[hi] - d.y[lo]
        prev = legs[n - 1] if n else None
        if prev is not None and rise < 0.4 * rom:
            fall = d.y[prev[1]] - d.y[lo]
            k = max(prev[1], lo - int(0.15 / _STEP_S))
            if fall > 1.5 * rise and -d.v[k:lo + 1].min() * 0.35 > d.v[lo:hi + 1].max():
                continue                                    # bounce after a dropped bar
        c0, sc = _ascent_start(d, lo, hi, rise)
        c1, se = _ascent_end(d, _idx(d, c0), hi, d.y[hi] - 0.05 * rise)
        c0, sc = _refine(d, (c0, sc), 1, 1, rise)
        c1, se = _refine(d, (c1, se), -1, -1, rise)
        end = legs[n + 1][0] if n + 1 < len(legs) else len(d.t) - 1
        ecc, dropped, reversed_ = None, False, False
        low = hi + int(np.argmin(d.y[hi:end + 1]))
        if d.y[hi] - d.y[low] >= 0.6 * rise:
            reversed_ = True
            # First arrival at the floor, not a later settling.
            floor = d.y[low] + 0.03 * rise
            low = hi + int(np.argmax(d.y[hi:low + 1] <= floor))
            low += int(np.argmin(d.y[low:min(low + int(0.4 / _STEP_S), end) + 1]))
            e0, _, e1, _ = _descent(d, hi, low, 0.5 * (d.y[hi] + d.y[low]))
            dropped = _is_drop(d, e0, e1, d.y[hi] - d.y[low])
            e0, _ = _refine(d, (e0, 0.0), 1, -1, rise)
            e1, _ = _refine(d, (e1, 0.0), -1, 1, rise)
            ecc = None if dropped or e1 - e0 < 0.1 else (max(e0, c1), e1)
        out.append(_Cand((c0, max(c1, c0 + _STEP_S)), sc, ecc, None, reversed_, dropped=dropped,
                         clipped=d.t[-1] - d.t[hi] < 0.1 and d.v[-1] > 3 * d.sv[-1], s_end=se))
    return out


def _merge_hitches(d: _Dense, piv: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """(low, high) legs; a dip smaller than half of the rise so far that climbs higher again is one pull."""
    legs: list[tuple[int, int]] = []
    for (a, s), (b, _) in zip(piv[:-1], piv[1:], strict=True):
        if s > 0:
            continue
        if legs:
            lo, hi = legs[-1]
            if d.y[hi] - d.y[a] < 0.5 * (d.y[hi] - d.y[lo]) and d.y[b] > d.y[hi]:
                legs[-1] = (lo, b)
                continue
            if d.y[a] - d.y[lo] > 0.5 * (d.y[hi] - d.y[lo]):
                continue                                    # wobble near lockout
        legs.append((a, b))
    return legs


def _is_drop(d: _Dense, e0: float, e1: float, height: float) -> bool:
    """Free fall versus controlled lowering, from the fall time (an absolute time bound without a scale)."""
    k = slice(_idx(d, e0), _idx(d, e1) + 1)
    if d.metres is None:
        return e1 - e0 < 0.45
    free = math.sqrt(2 * height * d.metres / _G)
    impact = -float(d.v[k].min()) * d.metres
    return e1 - e0 < 1.7 * free and impact > 0.6 * _G * free


# ---------- outcome ----------
def _outcome(d: _Dense, c: _Cand, rise: float, peers: float | None, lift: Lift, last: bool
             ) -> tuple[RepOutcome, float]:
    if c.reference_rom is None and (lift == Lift.deadlift and peers is None):
        return _lone_pull(d, c, rise)
    ref = c.reference_rom if c.reference_rom is not None else peers
    if ref is None:
        return RepOutcome.uncertain, 0.3
    frac = rise / ref
    margin = 2 * d.noise_p / ref
    if frac >= _COMPLETE_FRAC + margin:
        held = d.t[-1] - c.con[1] > 0.2
        return RepOutcome.completed, 0.9 if held and frac > 0.93 else 0.7
    if frac < _FAIL_FRAC - margin:
        if c.clipped and not c.reversed_:
            return RepOutcome.uncertain, 0.3                # recording ends mid-drive
        if c.reversed_:
            return RepOutcome.failed, 0.9 if frac < 0.65 else 0.75
        if c.stalled:
            return RepOutcome.failed, 0.6
    if last and c.reversed_ and c.reference_rom is not None and frac < _COMPLETE_FRAC - margin:
        return RepOutcome.failed, 0.6                       # nearly locked out, came down, set over
    return RepOutcome.uncertain, 0.4


def _lone_pull(d: _Dense, c: _Cand, rise: float) -> tuple[RepOutcome, float]:
    """A single deadlift has no peer: use absolute height, the hold at the top and reversal."""
    if c.clipped:
        return RepOutcome.uncertain, 0.3
    k = _idx(d, c.con[1])
    top = d.y[k]
    after = np.flatnonzero(np.abs(d.y[k:] - top) > max(0.04 * rise, 4 * d.noise_p))
    hold = (int(after[0]) if len(after) else len(d.y) - k) * _STEP_S
    score = 1.0 if hold >= 0.4 else (-0.5 if hold < 0.25 and c.reversed_ else 0.0)
    if d.metres is not None:
        h = rise * d.metres
        score += 1.5 if h >= 0.42 else 0.5 if h >= 0.33 else -1.0 if h >= 0.28 else -2.0
    if score >= 1:
        return RepOutcome.completed, min(0.45 + 0.15 * score, 0.85)
    if score <= -1 and c.reversed_:
        return RepOutcome.failed, min(0.4 + 0.15 * -score, 0.8)
    return RepOutcome.uncertain, 0.35


# ---------- sticking region ----------
def _sticking(m: MotionSeries, d: _Dense, con: tuple[float, float], failed: bool, unit: str
              ) -> StickingRegion | None:
    a, b = _idx(d, con[0]), _idx(d, con[1])
    if failed and b > a:
        b = a + int(np.argmax(d.y[a:b + 1]))                # after the peak the bar is falling, not sticking
    if b - a < int(0.25 / _STEP_S):
        return None
    v, y, sv = d.v[a:b + 1], d.y[a:b + 1], d.sv[a:b + 1]
    rom = float(y[-1] - y[0])
    if rom <= 0:
        return None
    if failed:
        # The first peak that is followed by a real slow-down; the stall itself is the minimum.
        pk = _first_peak(v, sv)
        mn = pk + int(np.argmin(v[pk:]))
        end = len(v) - 1
        if v[pk] - v[mn] < 3 * math.hypot(sv[pk], sv[mn]):
            return None
    else:
        before = np.maximum.accumulate(v)
        after = np.maximum.accumulate(v[::-1])[::-1]
        prominence = np.minimum(before, after) - v
        mn = int(np.argmax(prominence))
        pk = int(np.argmax(v[:mn + 1]))
        rec = mn + int(np.argmax(v[mn:]))
        noise = math.hypot(sv[mn], max(sv[pk], sv[rec]))
        if prominence[mn] < _DIP_SIGMAS * noise or prominence[mn] < 0.08 * v[pk]:
            return None
        back = np.flatnonzero(v[mn:] >= 0.999 * min(v[pk], v[rec]))
        end = mn + int(back[0])
    h = np.clip((y - y[0]) / rom, 0, 1)
    vmin, k = max(float(v[mn]), 0.0) if failed else float(v[mn]), a + mn
    if _in_gap(m, (float(d.t[k]),)):
        return None
    sigma = math.hypot(float(sv[mn]), vmin * m.scale.sigma_rel)
    return StickingRegion(
        start_s=float(d.t[a + pk]), min_s=float(d.t[k]), end_s=float(d.t[a + end]),
        start_height=float(h[pk]), min_height=float(h[mn]), end_height=float(h[end]),
        min_velocity=Measure(value=vmin, unit=unit, sigma=sigma,
                             confidence=_conf(sigma, max(abs(vmin), 0.3 * float(v[pk]))), basis=_basis(m)),
        depth=float(np.clip(1 - vmin / v[pk], 0, 1)))


def _first_peak(v: np.ndarray, sv: np.ndarray) -> int:
    pk = 0
    for k in range(1, len(v)):
        if v[k] > v[pk]:
            pk = k
        elif v[pk] - v[k] > max(3 * math.hypot(sv[pk], sv[k]), 0.1 * v[pk]) and v[pk] > 3 * sv[pk]:
            break
    return pk


# ---------- measures ----------
def _basis(m: MotionSeries) -> Basis:
    return Basis.measured if m.scale.unit == "m" else Basis.estimated


def _conf(sigma: float, size: float) -> float:
    """1 at zero relative error, 0.5 at 10 %, falling to 0."""
    return float(1 / (1 + (10 * sigma / max(abs(size), 1e-9)) ** 2))


def _in_gap(m: MotionSeries, times: tuple[float, ...]) -> bool:
    return any(p < t < q for p, q in gaps(m) for t in times)


def _duration(span: tuple[float, float], s: float, gap: bool) -> Measure:
    if gap:
        return Measure.missing("s", "The bar was hidden at the start or end of this phase.")
    dur = span[1] - span[0]
    return Measure(value=dur, unit="s", sigma=s, confidence=_conf(s, dur), basis=Basis.measured)


def _finish(track: GhostTrack, m: MotionSeries, d: _Dense, index: int, lift: Lift, *,
            con: tuple[float, float], s_con: float, s_end: float,
            ecc: tuple[float, float] | None, no_ecc: str,
            pause: tuple[float, float] | None, start: float, end: float, outcome: RepOutcome,
            outcome_conf: float, clipped: bool, manual: bool) -> GhostRep:
    unit = m.scale.unit
    vunit = "m/s" if unit == "m" else f"{unit}/s"
    t = np.asarray(m.t)
    seen = np.asarray(m.observed, bool)
    basis, rel = _basis(m), m.scale.sigma_rel
    inside = (t >= con[0] - 1e-9) & (t <= con[1] + 1e-9)
    whole = (t >= start - 1e-9) & (t <= end + 1e-9)
    covered = float(seen[inside].mean()) if inside.any() else 0.0
    covered_all = float(seen[whole].mean()) if whole.any() else 0.0
    out_of_clip = con[0] < t[0] - 0.05 or con[1] > t[-1] + 0.05
    gap_ends = _in_gap(m, con) or out_of_clip

    a, b = _idx(d, con[0]), max(_idx(d, con[1]), _idx(d, con[0]) + 1)
    b = min(b, len(d.t) - 1)
    dur = con[1] - con[0]
    y0, y1 = d.y[a], d.y[b]
    sp = np.interp(con, t, m.sigma_pos)
    rise = float(y1 - y0)
    s_rand = math.hypot(*sp, d.noise_p)                     # last term: which instant counts as rest
    s_dur = math.hypot(s_con, s_end)

    def length(value: float, s: float, u: str) -> Measure:
        total = math.hypot(s, value * rel)                  # scale error multiplies every length
        return Measure(value=value, unit=u, sigma=total, basis=basis,
                       confidence=_conf(total, value) * covered)

    if gap_ends:
        why = "The bar was hidden at the start or end of the lift."
        rom, mean_v = Measure.missing(unit, why), Measure.missing(vunit, why)
    else:
        rom = length(rise, s_rand, unit)
        # Moving a boundary into rest changes the duration but hardly the height.
        mean = rise / dur
        mean_v = length(mean, math.hypot(s_rand / dur, mean * s_dur / dur), vunit)
    k = a + int(np.argmax(d.v[a:b + 1]))
    if out_of_clip or covered < 0.5 or _in_gap(m, (float(d.t[k]),)):
        peak_v = Measure.missing(vunit, "The bar was hidden during the fastest part of the lift.")
    else:
        peak_v = length(float(d.v[k]), float(d.sv[k]), vunit)
    if out_of_clip or not (inside & seen).any() or _in_gap(m, (con[0],)):
        drift = Measure.missing(unit, "The bar was hidden at the start of the lift.")
    else:
        x = np.asarray(m.x)
        x0 = float(np.interp(con[0], t, x))
        off = np.where(inside & seen, np.abs(x - x0), -1.0)
        j = int(np.argmax(off))
        drift = length(float(off[j]), math.hypot(float(sp[0]), m.sigma_pos[j]), unit)
        drift.confidence = _conf(drift.sigma or 0.0, max(drift.value or 0.0, 0.1 * abs(rise))) * covered

    ecc_m = (Measure.missing("s", no_ecc) if ecc is None
             else _duration(ecc, s_con * math.sqrt(2), _in_gap(m, ecc)))
    if pause is not None:
        pause_m = _duration(pause, s_con * math.sqrt(2), _in_gap(m, pause))
    else:
        pause_m = Measure.missing("s", "No clear pause: the turnaround is too quick to time on this video."
                                  if lift != Lift.deadlift else "A deadlift starts from the floor.")
    bounds = tuple(x for s in (con, ecc, pause) if s for x in s)
    hidden = _in_gap(m, bounds) or out_of_clip
    conf = covered_all * _conf(s_con, max(dur, 0.3) * 0.5) * _conf(s_rand, max(abs(rise), 1e-9))
    conf *= (0.5 if hidden else 1.0) * (0.6 if clipped else 1.0)
    conf = 1.0 * covered_all if manual and not hidden else conf
    review = hidden or conf < 0.5 or s_con > 0.12 or outcome == RepOutcome.uncertain or outcome_conf < 0.5
    return GhostRep(
        index=index, start_s=start, end_s=end,
        eccentric=PhaseSpan(start_s=ecc[0], end_s=ecc[1]) if ecc else None,
        pause=PhaseSpan(start_s=pause[0], end_s=pause[1]) if pause else None,
        concentric=PhaseSpan(start_s=con[0], end_s=con[1]),
        order="concentric_first" if lift == Lift.deadlift else "eccentric_first",
        outcome=outcome, outcome_confidence=outcome_conf, boundary_sigma_s=s_con,
        confidence=float(np.clip(conf, 0, 1)), needs_review=review, source="manual" if manual else "auto",
        rom=rom, mean_velocity=mean_v, peak_velocity=peak_v,
        concentric_duration=_duration(con, s_dur, gap_ends), eccentric_duration=ecc_m, pause_duration=pause_m,
        drift=drift,
        sticking=None if gap_ends else _sticking(m, d, con, outcome == RepOutcome.failed, vunit))


# ---------- entry point ----------
def segment(track: GhostTrack, motion: MotionSeries, lift: Lift,
            corrections: Corrections = Corrections(),  # noqa: B008 - frozen signature, never mutated
            declared_outcome: RepOutcome | None = None) -> list[GhostRep]:
    """Find the reps. ``corrections.reps`` replaces them entirely; ``declared_outcome`` sets the last one."""
    d = _dense(track, motion, lift)
    if d is None:
        return []
    reps = (_manual(track, motion, d, lift, corrections) if corrections.reps is not None
            else _auto(track, motion, d, lift))
    if declared_outcome is not None and reps:
        last = reps[-1]
        failed = declared_outcome == RepOutcome.failed
        span = (last.concentric.start_s, last.concentric.end_s)
        hidden = last.rom.value is None
        last.sticking = None if hidden else _sticking(motion, d, span, failed, last.peak_velocity.unit)
        last.outcome, last.outcome_confidence = declared_outcome, 1.0
        # The user settled the outcome, so only tracking or boundary doubts still need a look.
        bounds = [x for s in (last.concentric, last.eccentric, last.pause) if s for x in (s.start_s, s.end_s)]
        last.needs_review = (last.confidence < 0.5 or last.boundary_sigma_s > 0.12
                             or _in_gap(motion, tuple(bounds)))
    return reps


def _auto(track: GhostTrack, m: MotionSeries, d: _Dense, lift: Lift) -> list[GhostRep]:
    cands = _concentric_first(d) if lift == Lift.deadlift else _eccentric_first(d)
    rises = [float(d.y[_idx(d, c.con[1])] - d.y[_idx(d, c.con[0])]) for c in cands]
    reps = []
    for n, (c, rise) in enumerate(zip(cands, rises, strict=True)):
        others = [r for k, r in enumerate(rises) if k != n and r >= 0.7 * max(rises)]
        peers = float(np.median(others)) if others else None
        outcome, oc = _outcome(d, c, rise, peers, lift, n == len(cands) - 1)
        if outcome == RepOutcome.failed:                    # the drive ends where the bar reverses
            i0, i1 = _idx(d, c.con[0]), _idx(d, c.con[1])
            top = float(d.t[i0 + int(np.argmax(d.y[i0:i1 + 1]))])
            if top - c.con[0] > 0.1:
                c.con = (c.con[0], min(c.con[1], top))
        pause = None
        if lift != Lift.deadlift and c.ecc is not None and c.paused:
            pause = (c.ecc[1], c.con[0])
        times = [*c.con, *(c.ecc or ())]
        why = ("The bar was dropped, not lowered." if c.dropped else
               "The lowering is not in the recording." if lift == Lift.deadlift or c.clipped else
               "No lowering phase was found.")
        reps.append(_finish(track, m, d, n + 1, lift, con=c.con, s_con=c.s_con, s_end=c.s_end,
                            ecc=c.ecc, no_ecc=why, pause=pause, start=min(times), end=max(times),
                            outcome=outcome, outcome_conf=oc, clipped=c.clipped, manual=False))
    return reps


def _manual(track: GhostTrack, m: MotionSeries, d: _Dense, lift: Lift, corrections: Corrections
            ) -> list[GhostRep]:
    def span(s: PhaseSpan | None) -> tuple[float, float] | None:
        return (s.start_s, s.end_s) if s and s.end_s > s.start_s else None

    usable = [o for o in corrections.reps or [] if o.concentric.end_s > o.concentric.start_s]
    usable.sort(key=lambda o: o.start_s)
    # A person clicks on frames, so a boundary is good to about one frame.
    return [_finish(track, m, d, n + 1, lift, con=span(o.concentric), s_con=d.frame_dt,
                    s_end=d.frame_dt, ecc=span(o.eccentric),
                    no_ecc="No lowering phase was marked.", pause=span(o.pause), start=o.start_s, end=o.end_s,
                    outcome=o.outcome, outcome_conf=0.0 if o.outcome == RepOutcome.uncertain else 1.0,
                    clipped=False, manual=True) for n, o in enumerate(usable)]


__all__ = ["segment", "MAX_GAP_S"]
