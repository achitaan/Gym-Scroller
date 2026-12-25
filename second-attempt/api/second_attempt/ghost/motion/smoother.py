"""Continuous-time Kalman filter + Rauch-Tung-Striebel smoother on irregular timestamps.

State [p, v, a] driven by white jerk. Velocity and acceleration are states, so they are estimated on the
raw clock with an exact posterior covariance; nothing is resampled or differenced.

Carried over from backend/src/calculation_service.py: only the goal (a smooth velocity trace). The IMU code
used a fixed 9-tap box filter and linear detrend, which flattens a sticking-region dip by an amount that
depends on fps. Here the bandwidth comes from the data:

* the ratio lambda = q / r^2 (process over measurement noise) is fitted by maximum likelihood on a grid;
* the noise level is profiled out, so an over- or under-confident tracker sigma is rescaled;
* lambda may vary slowly in time (kernel-smoothed local likelihood), so a violent event such as a dropped
  bar does not make the whole clip noisy, and rest does not over-smooth the lift.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_LOG_LAMBDA = np.arange(0.0, 11.01, 0.5)       # log10(q / r^2), 1/s^5
_LOCAL_SD_S = 0.20                             # kernel width of the local likelihood
_PRIOR_SD_DEX = 1.0                            # local departure from the clip-wide log10 lambda
_NOISE_SCALE = (0.3, 6.0)                      # allowed rescaling of the tracker's own sigma


@dataclass(frozen=True)
class Smoothed:
    p: np.ndarray
    v: np.ndarray
    a: np.ndarray
    sp: np.ndarray
    sv: np.ndarray
    sa: np.ndarray
    noise_scale: float


def _phi(dt: float) -> np.ndarray:
    return np.array([[1.0, dt, 0.5 * dt * dt], [0.0, 1.0, dt], [0.0, 0.0, 1.0]])


def _q(dt: float) -> np.ndarray:
    return np.array([[dt**5 / 20, dt**4 / 8, dt**3 / 6],
                     [dt**4 / 8, dt**3 / 3, dt**2 / 2],
                     [dt**3 / 6, dt**2 / 2, dt]])


def _prior(z: np.ndarray, t: np.ndarray, r: np.ndarray, seen: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Wide but scale-equivariant prior on the first state."""
    k = np.flatnonzero(seen)
    span = max(float(np.ptp(z[k])), float(np.median(r[k])))
    m = np.array([z[k[0]], 0.0, 0.0])
    return m, np.diag([(10 * r[k[0]]) ** 2 + span**2, (10 * span) ** 2, (100 * span) ** 2])


def _grid_loglik(t, z, r, seen, r0) -> tuple[np.ndarray, np.ndarray]:
    """Innovation^2/S and log S for every lambda in the grid, vectorised over the grid."""
    g = len(_LOG_LAMBDA)
    lam = 10.0**_LOG_LAMBDA * r0**2
    m0, p0 = _prior(z, t, r, seen)
    m = np.tile(m0, (g, 1))
    cov = np.tile(p0, (g, 1, 1))
    e2 = np.zeros((g, len(t)))
    ls = np.zeros((g, len(t)))
    for k in range(len(t)):
        if k:
            dt = t[k] - t[k - 1]
            f = _phi(dt)
            m = m @ f.T
            cov = f @ cov @ f.T + lam[:, None, None] * _q(dt)
        if not seen[k]:
            continue
        s = cov[:, 0, 0] + r[k] ** 2
        e = z[k] - m[:, 0]
        gain = cov[:, :, 0] / s[:, None]
        m = m + gain * e[:, None]
        cov = cov - gain[:, :, None] * cov[:, None, 0, :]
        cov = 0.5 * (cov + cov.transpose(0, 2, 1))
        e2[:, k] = e * e / s
        ls[:, k] = np.log(s)
    return e2, ls


def _fit_lambda(t, z, r, seen, r0) -> tuple[np.ndarray, float]:
    """Time-varying log10 lambda and the global noise scale."""
    e2, ls = _grid_loglik(t, z, r, seen, r0)
    use = seen.copy()
    use[np.flatnonzero(seen)[:3]] = False       # these innovations only resolve the diffuse prior
    n = int(use.sum())
    if n < 8:
        # Too few samples to learn a bandwidth: broad default, tracker sigma taken at face value.
        return np.full(len(t), 6.0), 1.0
    s2 = np.clip(e2[:, use].mean(axis=1), _NOISE_SCALE[0] ** 2, _NOISE_SCALE[1] ** 2)
    ll = -0.5 * (e2[:, use].sum(axis=1) / s2 + ls[:, use].sum(axis=1) + n * np.log(s2))
    j = int(np.argmax(ll))
    centre = _LOG_LAMBDA[j]
    # Local likelihood with the noise level held at its global value.
    step = -0.5 * (e2 / s2[j] + ls) * use
    d = (t[:, None] - t[None, :]) / _LOCAL_SD_S if len(t) <= 1500 else None
    if d is not None:
        local = step @ np.exp(-0.5 * d * d).T
    else:
        local = np.empty_like(step)
        for k in range(len(t)):
            a, b = np.searchsorted(t, [t[k] - 4 * _LOCAL_SD_S, t[k] + 4 * _LOCAL_SD_S])
            w = np.exp(-0.5 * ((t[a:b] - t[k]) / _LOCAL_SD_S) ** 2)
            local[:, k] = step[:, a:b] @ w
    local = local - 0.5 * (((_LOG_LAMBDA - centre) / _PRIOR_SD_DEX) ** 2)[:, None]
    w = np.exp(local - local.max(axis=0))
    return (_LOG_LAMBDA @ w) / w.sum(axis=0), float(np.sqrt(s2[j]))


def _rts(t, z, r, seen, q) -> tuple[np.ndarray, np.ndarray]:
    n = len(t)
    m, cov = _prior(z, t, r, seen)
    mf, pf = np.empty((n, 3)), np.empty((n, 3, 3))
    mp, pp = np.empty((n, 3)), np.empty((n, 3, 3))
    eye = np.eye(3)
    fs = [eye] * n
    for k in range(n):
        if k:
            dt = t[k] - t[k - 1]
            fs[k] = _phi(dt)
            m = fs[k] @ m
            cov = fs[k] @ cov @ fs[k].T + 0.5 * (q[k] + q[k - 1]) * _q(dt)
        mp[k], pp[k] = m, cov
        if seen[k]:
            gain = cov[:, 0] / (cov[0, 0] + r[k] ** 2)
            m = m + gain * (z[k] - m[0])
            ikh = eye.copy()
            ikh[:, 0] -= gain
            cov = ikh @ cov @ ikh.T + np.outer(gain, gain) * r[k] ** 2      # Joseph form
        mf[k], pf[k] = m, cov
    ms, ps = mf.copy(), pf.copy()
    for k in range(n - 2, -1, -1):
        # Scale to unit diagonal before solving: entries span many decades at small dt.
        d = 1.0 / np.sqrt(np.diag(pp[k + 1]))
        a = pp[k + 1] * d[:, None] * d[None, :]
        c = (np.linalg.solve(a, (fs[k + 1] @ pf[k]) * d[:, None]) * d[:, None]).T
        ms[k] = mf[k] + c @ (ms[k + 1] - mp[k + 1])
        ps[k] = pf[k] + c @ (ps[k + 1] - pp[k + 1]) @ c.T
        ps[k] = 0.5 * (ps[k] + ps[k].T)
    return ms, ps


def smooth(t: np.ndarray, z: np.ndarray, r: np.ndarray, seen: np.ndarray) -> Smoothed:
    """Smooth one axis. ``z`` and ``r`` are ignored where ``seen`` is False. ``t`` strictly increasing."""
    t = np.asarray(t, float) - float(t[0])
    z = np.where(seen, z, 0.0).astype(float)
    r = np.where(seen, r, 1.0).astype(float)
    r0 = float(np.median(r[seen]))
    scale = 1.0
    ms = ps = None
    for it in range(3):
        loglam, scale = _fit_lambda(t, z, r, seen, r0)
        ms, ps = _rts(t, z, r * scale, seen, 10.0**loglam * (r0 * scale) ** 2)
        if it == 2 or seen.sum() < 8:
            break
        # Isolated tracker glitches: leave-one-out residual far outside its own prediction.
        rr = (r * scale) ** 2
        lev = np.clip(1 - ps[:, 0, 0] / rr, 1e-3, None)
        loo = np.abs(z - ms[:, 0]) / np.sqrt(rr * lev)
        mad = float(np.median(loo[seen])) / 0.6745
        loo = np.where(seen, loo / max(mad, 1e-9), 0.0)
        peak = np.maximum(np.r_[0, loo[:-1]], np.r_[loo[1:], 0])
        bad = (loo > 7.0) & (loo >= peak)
        bad[[0, -1]] = False
        if not bad.any():
            break
        r = np.where(bad, r * loo, r)
    sd = np.sqrt(np.clip(np.diagonal(ps, axis1=1, axis2=2), 0, None))
    return Smoothed(ms[:, 0], ms[:, 1], ms[:, 2], sd[:, 0], sd[:, 1], sd[:, 2], scale)
