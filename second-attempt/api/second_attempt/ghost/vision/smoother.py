"""Fixed-interval smoother for one track.

Per axis it solves the banded least-squares problem equivalent to a constant-acceleration RTS pass,
with one addition an RTS filter lacks: optical flow enters as a relative measurement between two
frames, so it carries motion detail without accumulating drift, while detections and rim fits are
absolute. Gaps are filled by the acceleration prior alone and come out with a large sigma.
"""

from __future__ import annotations

import numpy as np
from scipy.linalg import cho_solve_banded, cholesky_banded


def smooth(
    t: np.ndarray,
    absolute: list[list[tuple[float, float, float]]],
    relative: dict[int, tuple[float, float, float]],
    accel_sigma: float,
) -> tuple[np.ndarray, np.ndarray]:
    """absolute[i] = [(x, y, sigma)], relative[i] = displacement i -> i+1. Returns (n,2) xy, (n,) sigma.

    accel_sigma: px/s^2 expected size of the bar acceleration.
    """
    n = len(t)
    count = np.array([len(a) for a in absolute])
    if count.sum() == 0:
        return np.full((n, 2), np.nan), np.full(n, np.inf)
    ai = np.repeat(np.arange(n), count)
    az = np.array([m for a in absolute for m in a])
    ri = np.array(sorted(relative), int)
    rz = np.array([relative[i] for i in ri]).reshape(-1, 3)
    bands0 = np.zeros((3, n))  # upper banded storage, 2 superdiagonals
    rhs0 = np.zeros((n, 2))
    if n > 2:
        h1, h2 = np.diff(t)[:-1], np.diff(t)[1:]
        c = np.stack([2 / (h1 * (h1 + h2)), -2 / (h1 * h2), 2 / (h2 * (h1 + h2))], 1)
        w = np.minimum((h1 + h2) / 2 * 30, 1.0) / accel_sigma**2  # same prior at 30 and 120 fps
        for p in range(3):
            for q in range(p, 3):
                bands0[2 - (q - p), np.arange(n - 2) + q] += w * c[:, p] * c[:, q]
    bands0[2] += 1e-9
    aw, rw = np.ones(len(az)), np.ones(len(rz))
    xy = np.zeros((n, 2))
    chol = None
    for _ in range(6):  # IRLS, Cauchy-like weights against outliers
        bands, rhs = bands0.copy(), rhs0.copy()
        wa = aw / az[:, 2] ** 2
        np.add.at(bands[2], ai, wa)
        np.add.at(rhs, ai, wa[:, None] * az[:, :2])
        if len(ri):
            wr = rw / rz[:, 2] ** 2
            np.add.at(bands[2], ri, wr)
            np.add.at(bands[2], ri + 1, wr)
            np.add.at(bands[1], ri + 1, -wr)
            np.add.at(rhs, ri + 1, wr[:, None] * rz[:, :2])
            np.add.at(rhs, ri, -wr[:, None] * rz[:, :2])
        chol = cholesky_banded(bands)
        xy = cho_solve_banded((chol, False), rhs)
        ea = np.hypot(*(xy[ai] - az[:, :2]).T) / az[:, 2]
        aw = 1 / (1 + (ea / 2.5) ** 2)
        if len(ri):
            er = np.hypot(*(xy[ri + 1] - xy[ri] - rz[:, :2]).T) / rz[:, 2]
            rw = 1 / (1 + (er / 2.5) ** 2)
    assert chol is not None
    var = _inverse_diagonal(chol)
    scale = max(1.0, float(np.sqrt(np.median(ea**2) / 1.386)))  # chi2, 2 dof median
    return xy, np.sqrt(var) * scale


def _inverse_diagonal(chol: np.ndarray) -> np.ndarray:
    """Diagonal of (U^T U)^-1 for banded upper U with two superdiagonals (Takahashi recursion)."""
    n = chol.shape[1]
    d = chol[2]
    u1 = np.append(chol[1, 1:], 0.0) / d  # U[i,i+1]/U[i,i]
    u2 = np.concatenate([chol[0, 2:], np.zeros(min(2, n))])[:n] / d
    z0, z1, z2 = np.zeros(n + 2), np.zeros(n + 2), np.zeros(n + 2)
    for i in range(n - 1, -1, -1):
        z1[i] = -u1[i] * z0[i + 1] - u2[i] * z1[i + 1]
        z2[i] = -u1[i] * z1[i + 1] - u2[i] * z0[i + 2]
        z0[i] = 1 / d[i] ** 2 - u1[i] * z1[i] - u2[i] * z2[i]
    return np.maximum(z0[:n], 0)
