"""Background motion: per-frame similarity to the reference (first) frame, keyframed against drift."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from second_attempt.ghost.contracts import CameraReport

from .decode import FrameStore

SIDE = 640  # working size; background motion is low frequency


@dataclass
class CameraMotion:
    to_ref: np.ndarray  # (n,2,3) analysis px frame i -> reference frame
    report: CameraReport
    failed: bool = False  # the camera moved and we could not follow it


def _compose(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a after b, both 2x3."""
    return np.column_stack([a[:, :2] @ b[:, :2], a[:, :2] @ b[:, 2] + a[:, 2]])


def _invert(a: np.ndarray) -> np.ndarray:
    return cv2.invertAffineTransform(a)


EYE = np.array([[1.0, 0, 0], [0, 1.0, 0]])


def estimate(
    store: FrameStore, plate: np.ndarray, r: float, people: list[np.ndarray | None] | None = None
) -> CameraMotion:
    """plate: (n,2) centre per frame in analysis px (NaN unknown). people: landmark arrays, analysis px."""
    n = len(store)
    s = min(1.0, SIDE / max(store.w, store.h))
    fps_step = max(1, round(n / max(store.t[-1] - store.t[0], 1e-6) / 30)) if n > 1 else 1

    def small(i: int) -> np.ndarray:
        g = store.gray(i)
        return cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else g

    def features(i: int, img: np.ndarray) -> np.ndarray | None:
        mask = np.full(img.shape, 255, np.uint8)
        k = max(2, int(0.02 * max(img.shape)))
        mask[:k], mask[-k:], mask[:, :k], mask[:, -k:] = 0, 0, 0, 0
        near = plate[max(0, i - 8 * fps_step) : i + 8 * fps_step + 1]
        for x, y in near[np.isfinite(near).all(1)][::2]:
            cv2.circle(mask, (int(x * s), int(y * s)), int(1.5 * r * s), 0, -1)
        if people is not None and people[i] is not None:
            q = people[i][:, :2] * s
            lo, hi = q.min(0) - r * s, q.max(0) + 0.6 * r * s
            cv2.rectangle(mask, (int(lo[0]), int(lo[1])), (int(hi[0]), int(hi[1])), 0, -1)
        # even spread: a busy corner must not define the camera
        pts = []
        gh, gw = img.shape[0] // 4 + 1, img.shape[1] // 4 + 1
        for gy in range(4):
            for gx in range(4):
                cell = (slice(gy * gh, (gy + 1) * gh), slice(gx * gw, (gx + 1) * gw))
                c = cv2.goodFeaturesToTrack(img[cell], 18, 0.02, 7, mask=mask[cell], blockSize=5)
                if c is not None:
                    pts.append(c[:, 0] + [gx * gw, gy * gh])
        return np.concatenate(pts).astype(np.float32) if pts else None

    lk = {"winSize": (21, 21), "maxLevel": 3, "criteria": (3, 25, 0.01)}
    to_ref = np.repeat(EYE[None], n, 0)
    inl_all, res_all, bad = [], [], 0
    key_i, key_img = 0, small(0)
    key_pts = features(0, key_img)
    key_ref, last = EYE, EYE  # key -> ref, and frame -> key for the previous frame
    done: list[int] = [0]
    for i in [*range(fps_step, n, fps_step), *([n - 1] if (n - 1) % fps_step else [])]:
        img = small(i)
        fit = None
        for attempt in range(2):
            fit = _match(key_img, img, key_pts, _invert(last), lk)
            if (fit is not None and fit[1] >= 0.45) or attempt or key_i == done[-1]:
                break
            j = done[-1]  # view changed: start a new keyframe at the previous frame
            key_ref = to_ref[j] if s == 1 else _rescale(to_ref[j], s)
            key_i, key_img = j, small(j)
            key_pts, last = features(j, key_img), EYE
        if fit is None or fit[1] < 0.25:
            bad += 1
            to_ref[i] = to_ref[done[-1]]
        else:
            last = _invert(fit[0])
            m = _compose(key_ref, last)
            to_ref[i] = _rescale(m, 1 / s)
            inl_all.append(fit[1])
            res_all.append(fit[2] / s)
        for j in range(done[-1] + 1, i):  # high frame rates: interpolate between solved frames
            w = (store.t[j] - store.t[done[-1]]) / (store.t[i] - store.t[done[-1]])
            to_ref[j] = (1 - w) * to_ref[done[-1]] + w * to_ref[i]
        done.append(i)

    f = store.scale
    mid = np.array([store.w / 2, store.h / 2, 1])
    shift = np.hypot(*((to_ref @ mid) - mid[:2]).T) * f
    rot = np.degrees(np.abs(np.arctan2(to_ref[:, 1, 0], to_ref[:, 0, 0])))
    inlier = float(np.median(inl_all)) if inl_all else 0.0
    resid = float(np.median(res_all)) * f if res_all else 0.0
    top, turn = float(np.max(shift, initial=0)), float(np.max(rot, initial=0))
    solved = len(done) - 1
    poor = solved > 0 and (bad / solved > 0.1 or inlier < 0.4)
    limit = max(1.0, 0.0015 * max(store.full_w, store.full_h))
    if poor:
        return CameraMotion(
            np.repeat(EYE[None], n, 0),
            CameraReport(
                compensated=False,
                max_shift_px=0.0,
                residual_px=resid,
                inlier_ratio=inlier,
                note="Too little stable background to measure camera motion.",
            ),
            failed=True,
        )
    if float(np.percentile(shift, 98)) < limit and turn < 0.15:
        return CameraMotion(
            np.repeat(EYE[None], n, 0),
            CameraReport(
                compensated=False,
                max_shift_px=0.0,
                residual_px=top,
                inlier_ratio=inlier,
                note="Camera is steady; no compensation needed.",
            ),
        )
    return CameraMotion(
        to_ref,
        CameraReport(
            compensated=True,
            max_shift_px=top,
            max_rotation_deg=turn,
            residual_px=resid,
            inlier_ratio=inlier,
            note="Background motion removed. Parallax from a camera that travels sideways is not removed.",
        ),
    )


def _rescale(m: np.ndarray, s: float) -> np.ndarray:
    """Similarity expressed in px of an image scaled by s."""
    return np.column_stack([m[:, :2], m[:, 2] * s])


def _match(
    key: np.ndarray, cur: np.ndarray, pts: np.ndarray | None, guess: np.ndarray, lk: dict
) -> tuple[np.ndarray, float, float] | None:
    """key -> cur similarity, inlier ratio (of all key points in view), residual px."""
    if pts is None or len(pts) < 12:
        return None
    init = (pts @ guess[:, :2].T + guess[:, 2]).astype(np.float32)
    h, w = cur.shape
    view = (init[:, 0] > 4) & (init[:, 1] > 4) & (init[:, 0] < w - 4) & (init[:, 1] < h - 4)
    if view.sum() < max(12, 0.35 * len(pts)):
        return None
    p, q0 = pts[view], init[view]
    q, ok, err = cv2.calcOpticalFlowPyrLK(
        key, cur, p[:, None], q0[:, None].copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk
    )
    good = (ok[:, 0] == 1) & (err[:, 0] < 25)
    if good.sum() < 10:
        return None
    a, b = p[good], q[good, 0]
    m, inl = cv2.estimateAffinePartial2D(
        a, b, method=cv2.RANSAC, ransacReprojThreshold=1.2, maxIters=500, confidence=0.995
    )
    if m is None or not 0.5 < np.hypot(m[0, 0], m[1, 0]) < 2:
        return None
    inl = inl[:, 0].astype(bool)
    # the consensus must be spread over the picture, not one moving object
    if inl.sum() < 10 or np.min(np.ptp(b[inl], axis=0) / [w, h]) < 0.2:
        return None
    res = a[inl] @ m[:, :2].T + m[:, 2] - b[inl]
    return m, float(inl.sum() / len(p)), float(np.sqrt(np.mean(np.sum(res**2, 1))))
