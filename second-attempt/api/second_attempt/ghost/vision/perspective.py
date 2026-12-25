"""Plane rectification and metric scale from the plate itself or from four user points."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from second_attempt.contracts import Calibration, QualityIssue
from second_attempt.ghost.contracts import Corrections, PerspectiveReport

MIN_YAW, MAX_YAW = 8.0, 35.0
MIN_SQUASH = 0.02


@dataclass
class Rectified:
    report: PerspectiveReport
    calibration: Calibration
    apply: Callable[[np.ndarray], np.ndarray]  # (n,2) reference-frame full px -> corrected px
    issues: list[QualityIssue]


def _spread(v: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(v - np.median(v)))) if len(v) else math.inf


def rectify(
    rims: np.ndarray,
    boxes: np.ndarray,
    plate_m: float | None,
    corr: Corrections,
    enabled: bool,
    radius_px: float | None = None,
) -> Rectified:
    """rims: (k,3) half-width, half-height, major semi-axis of verified rims; boxes: (k,2) half-width/height.

    Camera yaw narrows the plate horizontally only. arccos turns 1 % of shape noise into 8 degrees, so a
    correction needs a squash that is clearly larger than the noise and than MIN_SQUASH.
    """
    issues: list[QualityIssue] = []
    if corr.quad is not None:
        done = _from_quad(corr, plate_m)
        if done is not None:
            return done
        issues.append(
            QualityIssue(
                code="off_axis",
                severity="info",
                message="The four plane points were not used: they need a real width and height "
                "and must form a convex shape.",
            )
        )
    yaw, method, note = None, "none", None
    aspect_term = 0.0
    if len(rims) >= 8:
        ratio = rims[:, 0] / rims[:, 1]
        mid, wobble = float(np.median(ratio)), _spread(ratio)
        yaw = math.degrees(math.acos(min(max(mid, 0.3), 1.0)))
        major = rims[:, 2]
        if wobble > 0.05:
            note, aspect_term = "Plate shape varies between frames; camera angle not corrected.", 0.01
        elif yaw > MIN_YAW and 1 - mid > max(MIN_SQUASH, wobble) and enabled:
            method = "ellipse"
            note = f"Horizontal distances stretched for a camera about {yaw:.0f} degrees off side-on."
    elif len(boxes) >= 3:
        # a box cannot separate camera yaw from a stack of plates seen at an angle: keep it in the error bar
        major = boxes.mean(1)
        aspect_term = abs(float(np.median(boxes[:, 0] / boxes[:, 1])) - 1) / 2
        note = "Plate rim not sharp enough to measure the camera angle."
    else:
        major = np.empty(0)
    if yaw is not None and yaw > MAX_YAW:
        issues.append(
            QualityIssue(
                code="off_axis",
                severity="warn",
                message=f"The camera is about {yaw:.0f} degrees off side-on. Film square to the "
                "end of the bar for reliable distances.",
            )
        )
    cosine = math.cos(math.radians(yaw)) if method == "ellipse" and yaw is not None else 1.0

    def apply(xy: np.ndarray) -> np.ndarray:
        if cosine == 1.0 or not np.isfinite(xy).any():
            return xy.copy()
        first = xy[np.isfinite(xy[:, 0])][0, 0]
        return np.column_stack([first + (xy[:, 0] - first) / cosine, xy[:, 1]])

    if radius_px:
        major = np.array([radius_px])
        aspect_term = max(aspect_term, 0.01)
    if plate_m is None or not len(major):
        cal = Calibration(method="none", plate_diameter_m=plate_m)
    else:
        r = float(np.median(major))
        rel = _spread(major) / r / math.sqrt(max(len(major) / 10, 1)) if len(major) > 1 else 0.01
        edge = (0.7 if len(rims) >= 8 else 1.5) / r  # rim localisation, px
        tilt = 0.0 if yaw is None else 0.02 * (max(yaw - MIN_YAW, 0) / 15)
        sigma = math.sqrt(rel**2 + 0.01**2 + edge**2 + tilt**2 + aspect_term**2)
        if r < 8:
            cal = Calibration(method="none", plate_diameter_m=plate_m)
        else:
            cal = Calibration(
                method="plate_diameter",
                metres_per_pixel=plate_m / (2 * r),
                sigma_rel=sigma,
                plate_diameter_m=plate_m,
            )
    report = PerspectiveReport(corrected=method != "none", method=method, yaw_deg=yaw, note=note)
    return Rectified(report, cal, apply, issues)


def _from_quad(corr: Corrections, plate_m: float | None) -> Rectified | None:
    """Homography of a user-marked vertical rectangle in the reference (first) frame."""
    if corr.quad_size_m is None or min(corr.quad_size_m) <= 0:
        return None
    q = np.array(corr.quad, np.float32)
    if not cv2.isContourConvex(q[:, None]) or cv2.contourArea(q) < 100:
        return None
    wm, hm = corr.quad_size_m
    wpx = (np.hypot(*(q[1] - q[0])) + np.hypot(*(q[2] - q[3]))) / 2
    hpx = (np.hypot(*(q[3] - q[0])) + np.hypot(*(q[2] - q[1]))) / 2
    mpp = float((wm / wpx + hm / hpx) / 2)
    tl = q[0]
    dst = np.array([[0, 0], [wm, 0], [wm, hm], [0, hm]], np.float32) / mpp + tl
    m = cv2.getPerspectiveTransform(q, dst.astype(np.float32))

    def apply(xy: np.ndarray) -> np.ndarray:
        out = np.full_like(xy, np.nan)
        ok = np.isfinite(xy).all(1)
        if ok.any():
            out[ok] = cv2.perspectiveTransform(xy[ok][:, None].astype(np.float64), m)[:, 0]
        return out

    sigma = math.hypot(0.015, 2.0 / min(wpx, hpx))  # click accuracy plus plane-to-bar depth mismatch
    return Rectified(
        PerspectiveReport(
            corrected=True,
            method="quad",
            note="Rectified to the four marked points. They must lie "
            "in the vertical plane the bar end moves in.",
        ),
        Calibration(method="manual", metres_per_pixel=mpp, sigma_rel=sigma, plate_diameter_m=plate_m),
        apply,
        [],
    )
