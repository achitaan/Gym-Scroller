"""Sub-pixel rim localisation: radial edge search around a predicted ellipse."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

N_RAYS = 72
_TH = np.arange(N_RAYS) * 2 * np.pi / N_RAYS
_COS, _SIN = np.cos(_TH), np.sin(_TH)
_IDX = np.arange(N_RAYS)
# radial offset of a perturbed ellipse, linear in (dx, dy, dr, ratio, skew)
_DESIGN = np.stack([_COS, _SIN, np.ones(N_RAYS), np.cos(2 * _TH), np.sin(2 * _TH)], 1)


@dataclass(frozen=True)
class Ellipse:
    cx: float
    cy: float
    rx: float  # half-width
    ry: float  # half-height
    skew: float = 0.0  # sin(2 theta) radial term; near zero for an upright camera

    @property
    def r(self) -> float:
        return float(np.sqrt(max(self.rx * self.ry, 1e-6)))

    def moved(self, cx: float, cy: float) -> Ellipse:
        return Ellipse(cx, cy, self.rx, self.ry, self.skew)

    @property
    def major(self) -> float:
        return (self.rx + self.ry) / 2 + float(np.hypot((self.rx - self.ry) / 2, self.skew))

    @property
    def minor(self) -> float:
        return (self.rx + self.ry) / 2 - float(np.hypot((self.rx - self.ry) / 2, self.skew))


@dataclass(frozen=True)
class RimFit:
    ellipse: Ellipse
    coverage: float  # share of the rim with a consistent edge, 0..1
    arc: float  # share of the six 60-degree sectors that contain rim support
    rms: float  # px


def _radii(e: Ellipse) -> np.ndarray:
    mean, diff = (e.rx + e.ry) / 2, (e.rx - e.ry) / 2
    return mean + diff * np.cos(2 * _TH) + e.skew * np.sin(2 * _TH)


def fit_rim(gray: np.ndarray, e: Ellipse, band: float = 0.12, free_shape: bool = True) -> RimFit | None:
    """Refine an ellipse to the strongest consistent radial edge within +-band of its rim."""
    if e.r < 6:
        return None
    cur, keep, rms = e, np.zeros(N_RAYS, bool), 0.0
    h, w = gray.shape
    for it in range(3):
        half = max(band * e.r * (1.0 if it == 0 else 0.6), 3.0)
        n = int(np.clip(2 * half / 0.6, 13, 61)) | 1
        off = np.linspace(-half, half, n)
        base = _radii(cur)
        rad = base[:, None] + off[None]
        mx = (cur.cx + rad * _COS[:, None]).astype(np.float32)
        my = (cur.cy + rad * _SIN[:, None]).astype(np.float32)
        prof = cv2.remap(gray, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        prof = cv2.GaussianBlur(prof, (5, 3), 0)
        grad = np.zeros_like(prof)
        grad[:, 1:-1] = np.abs(prof[:, 2:] - prof[:, :-2]) / 2
        grad *= np.exp(-0.5 * (off / (0.6 * half)) ** 2)[None]
        k = np.clip(grad.argmax(1), 1, n - 2)
        peak = grad[_IDX, k]
        px, py = mx[_IDX, k], my[_IDX, k]
        inside = (px > 1) & (py > 1) & (px < w - 2) & (py < h - 2)
        a, b, c = grad[_IDX, k - 1], peak, grad[_IDX, k + 1]
        den = a - 2 * b + c
        safe = np.where(np.abs(den) > 1e-6, den, 1)
        sub = np.where(np.abs(den) > 1e-6, 0.5 * (a - c) / safe, 0)
        d = off[k] + np.clip(sub, -1, 1) * (off[1] - off[0])
        ok = inside & (peak > max(1.0, 0.25 * float(np.median(peak))))
        if ok.sum() < 16:
            return None
        cols = 5 if free_shape else 3
        design = _DESIGN[:, :cols]
        lam = np.diag([0.05, 0.05, 0.05, 1.0, 4.0][:cols])
        x, res = np.zeros(cols), d
        tol = max(0.02 * e.r, 1.0)
        wts = ok.astype(float)
        for _ in range(5):
            aw = design * wts[:, None]
            x = np.linalg.solve(aw.T @ design + lam, aw.T @ d)
            res = d - design @ x
            wts = ok / (1 + (res / tol) ** 2) ** 2
        keep = ok & (np.abs(res) < 1.5 * tol)
        if keep.sum() < 12:
            return None
        rms = float(np.sqrt(np.mean(res[keep] ** 2)))
        mean = (cur.rx + cur.ry) / 2 + x[2]
        diff = (cur.rx - cur.ry) / 2 + (x[3] if free_shape else 0)
        skew = cur.skew + (x[4] if free_shape else 0)
        cur = Ellipse(
            float(cur.cx + x[0]), float(cur.cy + x[1]), float(mean + diff), float(mean - diff), float(skew)
        )
        if min(cur.rx, cur.ry) < 0.4 * e.r or not 0.6 * e.r < cur.r < 1.5 * e.r:
            return None
    arc = float(np.mean([keep[s * 12 : (s + 1) * 12].sum() >= 4 for s in range(6)]))
    return RimFit(cur, float(keep.mean()), arc, rms)


def ring_evidence(gray: np.ndarray, e: Ellipse) -> float:
    """0..1: how much of the interior is explained by concentric rings / a hub (plates, not faces)."""
    fr = np.linspace(0.08, 0.92, 24)
    base = _radii(e)
    mx = (e.cx + fr[None] * (base * _COS)[:, None]).astype(np.float32)
    my = (e.cy + fr[None] * (base * _SIN)[:, None]).astype(np.float32)
    p = cv2.remap(gray, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    total = float(p.var())
    if total < 4:
        return 0.0
    return float(np.clip(np.median(p, axis=0).var() / total, 0, 1))
