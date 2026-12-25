"""Signal helpers. The first three are ported from Gym-Scroller's calculation_service.py."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

HALF_WINDOW_S = 0.18        # half width of the local cubic; short enough to keep a 0.25 s sticking dip
CLEAN_NOISE = 0.005         # noise as a share of the travel at which HALF_WINDOW_S is right (1 px in 200)
MAX_WIDENING = 1.6          # beyond 0.29 s a sticking dip would be smoothed away
MIN_WINDOW_SAMPLES = 6      # a cubic has 4 unknowns; fewer than 6 samples leaves nothing to average
MIN_WINDOW_SHARE = 0.7      # of the window that samples have to cover before it stops widening
SLOW_FRAME_S = 0.07         # phones drop to 15 fps in the dark; a longer step is a hole, not a slow frame
MAX_BRIDGE_S = 0.35         # longer gaps can hide a whole sticking region, so they are never bridged
OUTLIER_MAD = 6.0           # Hampel threshold; far beyond Gaussian noise, catches tracker jumps only
OUTLIER_FLOOR_PX = 4.0      # never reject a sample that is within normal tracker wobble
NOISE_FLOOR_PX = 0.3        # optical flow wanders slowly; residuals cannot see that, so never claim less


def smooth(x: np.ndarray, k: int = 9) -> np.ndarray:
    """Centred moving average with edge padding (``k`` odd)."""
    if k < 2 or x.size == 0:
        return x
    pad = k // 2
    return np.convolve(np.pad(x, (pad, pad), mode="edge"), np.ones(k) / k, mode="valid")


def linear_trend(y: np.ndarray, t: np.ndarray) -> float:
    """Slope of the least-squares line; the part ``_linear_detrend`` used to remove."""
    return float(np.polyfit(t, y, 1)[0]) if t.size > 1 else 0.0


def resample_to(x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> np.ndarray:
    return np.interp(grid, x, y)


def mad_sigma(x: np.ndarray) -> float:
    """Robust standard deviation."""
    return float(1.4826 * np.median(np.abs(x - np.median(x)))) if x.size else 0.0


def outliers(y: np.ndarray, k: int = 7) -> np.ndarray:
    """Hampel filter: True where a sample is far from its running median."""
    if y.size < k:
        return np.zeros(y.size, bool)
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(y, k // 2, mode="edge"), k)
    residual = np.abs(y - np.median(windows, axis=1))
    return residual > max(OUTLIER_MAD * 1.4826 * float(np.median(residual)), OUTLIER_FLOOR_PX)


@dataclass
class LocalFit:
    value: np.ndarray
    velocity: np.ndarray
    acceleration: np.ndarray
    value_gain: np.ndarray       # multiply by the sample noise to get 1-sigma of ``value``
    velocity_gain: np.ndarray    # same for ``velocity``


def half_window(noise: float, travel: float) -> float:
    """Noisier tracks get a wider window. 2/11 is the exponent that balances noise against bias for the slope of a
    local cubic: the variance falls with h^3 while the squared bias grows with h^8."""
    share = noise / max(travel, 1e-9)
    return HALF_WINDOW_S * float(np.clip((share / CLEAN_NOISE) ** (2 / 11), 1.0, MAX_WIDENING))


def local_cubic(t: np.ndarray, y: np.ndarray, grid: np.ndarray, half_s: float = HALF_WINDOW_S) -> LocalFit:
    """Savitzky-Golay generalised to irregular timestamps.

    A cubic is fitted by least squares around every grid time. The window widens where samples are missing, and
    the covariance of each fit says how much the noise is amplified there. ``y`` is (samples, channels).
    """
    # Time covered, not a number of samples: phones change their frame rate within one clip, and counting samples would
    # stretch the window over the slow part until real speed changes are gone.
    longest = max(SLOW_FRAME_S, 1.5 * float(np.median(np.diff(t))))
    steps = np.minimum(np.diff(t), longest)
    steps = np.concatenate([[steps[0]], steps, [steps[-1]]])
    covered = np.concatenate([[0.0], np.cumsum((steps[:-1] + steps[1:]) / 2)])
    wanted_time = min(MIN_WINDOW_SHARE * 2 * half_s, covered[-1])
    wanted = min(MIN_WINDOW_SAMPLES, t.size)
    half = np.full(grid.size, half_s)
    for _ in range(12):
        lo, hi = np.searchsorted(t, grid - half), np.searchsorted(t, grid + half, side="right")
        thin = (hi - lo < wanted) | (covered[hi] - covered[lo] < wanted_time - 1e-9)
        if not thin.any():
            break
        half[thin] *= 1.25
    index = lo[:, None] + np.arange(int((hi - lo).max()))
    mask = index < hi[:, None]
    index = np.minimum(index, t.size - 1)
    u = (t[index] - grid[:, None]) / half[:, None]
    powers = np.where(mask[..., None], u[..., None] ** np.arange(4), 0.0)
    inverse = np.linalg.pinv(np.einsum("nki,nkj->nij", powers, powers), hermitian=True)
    coef = np.einsum("nij,nkj,nkc->nic", inverse, powers, y[index], optimize=True)
    h = half[:, None]
    return LocalFit(coef[:, 0], coef[:, 1] / h, 2 * coef[:, 2] / h**2,
                    np.sqrt(np.clip(inverse[:, 0, 0], 0, 1)), np.sqrt(np.maximum(inverse[:, 1, 1], 0)) / half)


def sample_noise(t: np.ndarray, y: np.ndarray) -> float:
    """1-sigma of one tracked sample in pixels, from leverage-corrected residuals."""
    fit = local_cubic(t, y[:, None], t)
    residual = (y - fit.value[:, 0]) / np.sqrt(np.maximum(1 - fit.value_gain**2, 0.05))
    return max(mad_sigma(residual), NOISE_FLOOR_PX)


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Inclusive index ranges where ``mask`` is True."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(int), [0]])))
    return [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2], strict=True)]
