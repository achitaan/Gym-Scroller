"""Robust reference band over >= 3 comparable reps, on the height axis."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import t as student

from .types import GhostCompareError, RepView, Side

MIN_REPS = 3
MIN_TO_REJECT = 5  # with fewer reps nobody can say which one is the odd one out
MAX_REJECT_SHARE = 0.4
OUTLIER_Z = 3.5
# finite-sample factors that make 1.4826 * MAD unbiased for normal data (Croux & Rousseeuw 1992)
_MAD_BN = {2: 1.196, 3: 1.495, 4: 1.363, 5: 1.206, 6: 1.200, 7: 1.140, 8: 1.129, 9: 1.107}


def robust_sd(q: np.ndarray, axis: int = 0) -> np.ndarray:
    n = q.shape[axis]
    med = np.median(q, axis=axis, keepdims=True)
    return 1.4826 * _MAD_BN.get(n, n / (n - 0.8)) * np.median(np.abs(q - med), axis=axis)


def widening(n: int) -> float:
    """Half-width in robust sds of a ~95 % range for one NEW rep: 1.96 when n is large."""
    return float(student.ppf(0.975, n - 1) * np.sqrt(1 + 1 / n))


@dataclass
class BandCurve:
    med: np.ndarray
    half: np.ndarray

    @property
    def sigma(self) -> np.ndarray:
        return self.half / 1.96


def _smooth(q: np.ndarray, w: int) -> np.ndarray:
    """Pool the spread over neighbouring heights; a pointwise MAD of few reps is erratic."""
    k = np.ones(2 * w + 1)
    ok = np.isfinite(q)
    num, den = np.convolve(np.where(ok, q, 0), k, "same"), np.convolve(ok, k, "same")
    return np.where(ok, num / np.maximum(den, 1), np.nan)


def curve(rows: np.ndarray, noise: np.ndarray) -> BandCurve:
    n = len(rows)
    med = np.median(rows, axis=0)  # NaN where any used rep is unobserved
    sd = np.maximum(_smooth(robust_sd(rows), max(1, rows.shape[1] // 14)), np.median(noise, axis=0))
    return BandCurve(med, widening(n) * sd)


def reject_outliers(
    views: list[RepView], sides: list[Side], x_floor: float, v_floor: float
) -> tuple[list[int], list[tuple[int, str]], list[str]]:
    """Drop whole reps, first by range of motion, then by mean curve distance. Never below 3 reps."""
    keep = list(range(len(views)))
    dropped: list[tuple[int, str]] = []
    notes: list[str] = []
    limit = min(int(MAX_REJECT_SHARE * len(views)), len(views) - MIN_REPS)
    roms = np.array([v.reach for v in views])

    def worst_rom() -> tuple[int, float, str]:
        q = roms[keep]
        med = float(np.median(q))
        z = np.abs(q - med) / max(float(robust_sd(q)), 0.03 * med)
        k = int(z.argmax())
        return keep[k], float(z[k]), f"range of motion {100 * (q[k] / med - 1):+.0f} % versus the other reps"

    def worst_curve() -> tuple[int, float, str]:
        x, v = np.array([sides[k].x for k in keep]), np.array([sides[k].v for k in keep])
        e = np.array([sides[k].t - views[k].cs for k in keep])
        dist = np.sqrt(
            np.nanmean(
                ((x - np.nanmedian(x, 0)) / x_floor) ** 2
                + ((v - np.nanmedian(v, 0)) / v_floor) ** 2
                + ((e - np.nanmedian(e, 0)) / 0.08) ** 2,
                axis=1,
            )
            / 3
        )
        med = float(np.median(dist))
        z = (dist - med) / max(float(robust_sd(dist)), 0.25 * med, 0.25)
        k = int(z.argmax())
        return keep[k], float(z[k]), "bar path or speed is far from the other reps over the whole lift"

    for test in (worst_rom, worst_curve):
        while True:
            k, z, why = test()
            if z <= OUTLIER_Z:
                break
            if len(views) < MIN_TO_REJECT or len(dropped) >= limit:
                notes.append(
                    f"{views[k].s.label} (rep {views[k].s.ref.rep}) looks unusual ({why}) but there "
                    "are too few reps to exclude it, so the band is wide."
                )
                break
            keep.remove(k)
            dropped.append((k, f"Outlier: {why} (robust z {z:.1f})."))
    return keep, dropped, notes


def require_enough(n: int) -> None:
    if n < MIN_REPS:
        raise GhostCompareError(
            "too_few_references",
            f"A reference band needs at least {MIN_REPS} comparable completed reps of this lift; {n} "
            f"{'is' if n == 1 else 'are'} usable. Film more reps, or compare with a single rep instead.",
        )
