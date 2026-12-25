"""2-D joint angles from 33 BlazePose landmarks, looked up at the same raw times as the bar."""

from __future__ import annotations

import numpy as np

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import JointComparison

from .types import RepView

LEFT = {"shoulder": 11, "elbow": 13, "wrist": 15, "hip": 23, "knee": 25, "ankle": 27, "heel": 29, "toe": 31}
CHAINS = {
    "knee": ("hip", "knee", "ankle"),
    "hip": ("shoulder", "hip", "knee"),
    "elbow": ("shoulder", "elbow", "wrist"),
    "shoulder": ("elbow", "shoulder", "hip"),
}
JOINTS = ("knee", "hip", "torso", "elbow", "shoulder")
MIN_SCORE = 0.5
MODEL_SIGMA_DEG = 5.0  # per rep; markerless 2-D angles are rarely better than this
MAX_GAP_S = 0.25


class PoseSeries:
    """Landmarks of one rep as arrays: t (n,), xy (n, 33, 2) in raw image px (y down), score (n, 33)."""

    def __init__(self, view: RepView) -> None:
        pad = 0.1
        rows = [
            f
            for f in view.s.track.frames
            if f.pose is not None and len(f.pose) == 33 and view.start - pad <= f.t <= view.end + pad
        ]
        self.t = np.array([f.t for f in rows])
        raw = np.array([[(p.x, p.y, p.score) for p in f.pose] for f in rows]).reshape(len(rows), 33, 3)
        self.xy, self.score = raw[..., :2], raw[..., 2]
        self.ok = len(rows) >= 5
        side = [LEFT[n] for n in ("shoulder", "elbow", "hip", "knee", "ankle")]
        self.off = 0
        if self.ok and self.score[:, np.add(side, 1)].mean() > self.score[:, side].mean():
            self.off = 1

    def point(self, name: str) -> tuple[np.ndarray, np.ndarray]:
        k = LEFT[name] + self.off
        return self.xy[:, k], self.score[:, k]

    def facing(self, lift: Lift) -> int:
        """+1: lifter faces image right, -1: left, 0: cannot tell. For bench: side the head is on."""
        if not self.ok:
            return 0
        (sh, a), (hip, b) = self.point("shoulder"), self.point("hip")
        size = np.linalg.norm(sh - hip, axis=1)

        def vote(dx: np.ndarray, score: np.ndarray, least: float) -> int:
            good = (score > MIN_SCORE) & (size > 1)
            if good.sum() < 5:
                return 0
            r = dx[good] / size[good]
            m = float(np.median(r))
            agree = float(np.mean(np.sign(r) == np.sign(m)))
            return int(np.sign(m)) if abs(m) > least and agree > 0.8 else 0

        if lift == Lift.bench:
            return vote((sh - hip)[:, 0], np.minimum(a, b), 0.5)
        (toe, c), (heel, d) = self.point("toe"), self.point("heel")
        feet = vote((toe - heel)[:, 0], np.minimum(c, d), 0.12)
        ears = self.xy[:, 7:9, 0].mean(1)
        nose = vote(self.xy[:, 0, 0] - ears, np.minimum(self.score[:, 0], self.score[:, 7:9].max(1)), 0.06)
        if feet and nose and feet != nose:
            return 0
        return feet or nose

    def angle(self, name: str) -> tuple[np.ndarray, np.ndarray]:
        """degrees and score per pose frame; torso = lean from vertical, others = joint angle."""
        if name == "torso":
            (sh, a), (hip, b) = self.point("shoulder"), self.point("hip")
            d = sh - hip
            return np.degrees(np.arctan2(np.abs(d[:, 0]), -d[:, 1])), np.minimum(a, b)
        (p, a), (q, b), (r, c) = (self.point(n) for n in CHAINS[name])
        u, w = p - q, r - q
        cross = u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]
        return np.degrees(np.arctan2(np.abs(cross), (u * w).sum(1))), np.minimum(np.minimum(a, b), c)

    def on_grid(self, name: str, t: np.ndarray) -> tuple[np.ndarray, float]:
        """Angle at raw times t (NaN in gaps) and its 1-sigma."""
        deg, score = self.angle(name)
        good = score >= MIN_SCORE
        if good.sum() < 5:
            return np.full(len(t), np.nan), MODEL_SIGMA_DEG
        tt, dd = self.t[good], deg[good]
        jitter = 1.4826 * float(np.median(np.abs(dd[1:-1] - (dd[:-2] + dd[2:]) / 2))) / np.sqrt(1.5)
        q = np.where(np.isfinite(t), t, tt[0] - 9)
        k = np.clip(np.searchsorted(tt, q), 1, len(tt) - 1)
        inside = (q >= tt[0] - 0.04) & (q <= tt[-1] + 0.04) & (tt[k] - tt[k - 1] <= MAX_GAP_S)
        return np.where(inside, np.interp(q, tt, dd), np.nan), float(np.hypot(MODEL_SIGMA_DEG, jitter))


def compare_joints(
    sub: PoseSeries, refs: list[PoseSeries], t_s: np.ndarray, t_r: list[np.ndarray]
) -> list[JointComparison]:
    """Subject vs the reference (or the median of several references)."""
    refs_ok = [(p, t) for p, t in zip(refs, t_r, strict=True) if p.ok]
    if not sub.ok or not refs_ok:
        return []
    out = []
    for name in JOINTS:
        a, sa = sub.on_grid(name, t_s)
        rows = [p.on_grid(name, t) for p, t in refs_ok]
        b = np.array([r[0] for r in rows])
        seen = np.isfinite(b).any(0)
        med = np.full(len(a), np.nan)
        if seen.any():
            med[seen] = np.nanmedian(b[:, seen], axis=0)
        delta = a - med
        if np.isfinite(delta).sum() < max(5, 0.15 * len(a)):
            continue
        out.append(
            JointComparison(
                name=name,
                subject_deg=nn(a, 2),
                reference_deg=nn(med, 2),
                delta_deg=nn(delta, 2),
                sigma_deg=round(float(np.hypot(sa, np.median([r[1] for r in rows]))), 2),
            )
        )
    return out


def nn(q: np.ndarray, digits: int = 6) -> list[float | None]:
    return [round(v, digits) if v == v and abs(v) != np.inf else None for v in np.asarray(q, float).tolist()]
