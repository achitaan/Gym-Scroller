"""Plate detectors. All coordinates are pixels of the image passed in, also when ``roi`` is used."""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .ellipse import Ellipse, fit_rim, ring_evidence
from .options import TrackOptions

log = logging.getLogger(__name__)
Roi = tuple[float, float, float, float]  # x0, y0, x1, y1

RFDETR_REPO = "ds-hub-sochi/barbell-near-plate-rfdetr"
FULL_ONNX, CROP_ONNX = "plate_retry_576.onnx", "plate_320.onnx"
# From the manifest.json published next to the weights; pinned here so the weights cannot change silently.
RFDETR_SHA256 = {
    FULL_ONNX: "01800f59a2c1adb3e00688d61ab8ea2f9db9c3864155c9cdae04de04ce245930",
    CROP_ONNX: "29e5a645023f759832cd256f72f8f11e92df6674e662677310bfd46bd8071f7f",
}


@dataclass(frozen=True)
class PlateDetection:
    cx: float
    cy: float
    rx: float
    ry: float
    angle: float = 0.0  # degrees, major axis; 0 for box detectors
    score: float = 0.0

    @property
    def r(self) -> float:
        return float(np.sqrt(max(self.rx * self.ry, 1e-6)))


class PlateDetector(Protocol):
    name: str
    pretrained: bool

    def detect(self, bgr: np.ndarray, roi: Roi | None = None) -> list[PlateDetection]: ...


class ModelFileError(RuntimeError):
    pass


def _clip_roi(roi: Roi, w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0 = int(np.clip(roi[0], 0, w - 2)), int(np.clip(roi[1], 0, h - 2))
    return x0, y0, int(np.clip(roi[2], x0 + 2, w)), int(np.clip(roi[3], y0 + 2, h))


def _nms(dets: list[PlateDetection], dist: float = 0.35) -> list[PlateDetection]:
    out: list[PlateDetection] = []
    for d in sorted(dets, key=lambda q: -q.score):
        if all(
            np.hypot(d.cx - o.cx, d.cy - o.cy) > dist * max(d.r, o.r) or not 0.6 < d.r / o.r < 1.6
            for o in out
        ):
            out.append(d)
    return out


class ClassicalPlateDetector:
    """Hough circle proposals, verified by an ellipse fit to the rim and by concentric structure.

    Works per image, so it cannot tell the working plate from a stored one; the track selection step
    (``tracker.choose_path``) adds the motion prior.
    """

    name = "classical-rim"
    pretrained = False

    def __init__(self, max_side: int = 480, limit: int = 14):
        self.max_side, self.limit = max_side, limit

    def detect(
        self, bgr: np.ndarray, roi: Roi | None = None, radius: float | None = None
    ) -> list[PlateDetection]:
        gray = bgr if bgr.ndim == 2 else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        x0, y0, x1, y1 = _clip_roi(roi, w, h) if roi else (0, 0, w, h)
        crop = gray[y0:y1, x0:x1]
        s = min(1.0, self.max_side / max(crop.shape))
        small = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else crop
        if min(small.shape) < 24:
            return []
        small = cv2.createCLAHE(2.0, (8, 8)).apply(cv2.medianBlur(small, 5))
        if radius:
            bands = [(0.8 * radius * s, 1.25 * radius * s)]
        else:
            side = max(h, w) * s
            bands = [(0.035 * side, 0.075 * side), (0.07 * side, 0.15 * side), (0.14 * side, 0.27 * side)]
        dets = []
        for lo, hi in bands:
            lo, hi = max(int(lo), 6), max(int(hi) + 1, 9)
            found = cv2.HoughCircles(
                small,
                cv2.HOUGH_GRADIENT,
                1.5,
                minDist=max(lo * 0.7, 6),
                param1=140,
                param2=22,
                minRadius=lo,
                maxRadius=hi,
            )
            if found is None:
                continue
            for cx, cy, r in found.reshape(-1, 3)[:24]:
                d = self._verify(
                    gray, Ellipse((cx + 0.5) / s - 0.5 + x0, (cy + 0.5) / s - 0.5 + y0, r / s, r / s)
                )
                if d is not None:
                    dets.append(d)
        return _nms(dets)[: self.limit]

    @staticmethod
    def _verify(gray: np.ndarray, e: Ellipse) -> PlateDetection | None:
        fit = fit_rim(gray, e, band=0.2)
        if fit is None or fit.coverage < 0.4 or fit.arc < 0.6:
            return None
        f = fit.ellipse
        if not 0.62 < f.rx / f.ry < 1.6:
            return None
        ring = ring_evidence(gray, f)
        score = fit.coverage * (0.55 + 0.45 * min(1.0, ring / 0.45)) * (1 - min(0.5, 8 * fit.rms / f.r))
        angle = float(np.degrees(0.5 * np.arctan2(f.skew, (f.rx - f.ry) / 2)))
        return PlateDetection(f.cx, f.cy, f.rx, f.ry, angle, float(np.clip(score, 0, 1)))


MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def rfdetr_preprocess(bgr: np.ndarray, side: int) -> np.ndarray:
    """RGB / 255, plain stretch to side x side (bilinear, no antialias, no letterbox), ImageNet norm, NCHW."""
    img = cv2.resize(bgr, (side, side), interpolation=cv2.INTER_LINEAR)
    x = (img[..., ::-1].astype(np.float32) / 255.0 - MEAN) / STD
    return x.transpose(2, 0, 1)[None]


def rfdetr_decode(
    boxes: np.ndarray,
    logits: np.ndarray,
    w: int,
    h: int,
    x0: float = 0,
    y0: float = 0,
    threshold: float = 0.2,
) -> list[PlateDetection]:
    """boxes (Q,4) normalised cxcywh; logits (Q,C), class 0 = plate, independent sigmoid scores."""
    p = 1 / (1 + np.exp(-np.clip(logits[:, 0].astype(np.float64), -50, 50)))
    out = []
    for j in np.nonzero(p >= threshold)[0]:
        cx, cy, bw, bh = boxes[j].astype(float)
        if bw <= 0 or bh <= 0:
            continue
        # normalised coordinates span pixel edges, ours are pixel centres
        out.append(
            PlateDetection(cx * w - 0.5 + x0, cy * h - 0.5 + y0, bw * w / 2, bh * h / 2, 0.0, float(p[j]))
        )
    return _nms(out, 0.25)


class RfDetrPlateDetector:
    """ONNX export of a fine-tuned near-plate detector (Apache-2.0). Full frame at 576, crops at 320."""

    name = "rfdetr-near-plate"
    pretrained = True

    def __init__(self, full_session, crop_session=None, threshold: float = 0.2):
        self.full, self.crop, self.threshold = full_session, crop_session or full_session, threshold

    @classmethod
    def from_dir(cls, model_dir: Path, threads: int | None = None) -> RfDetrPlateDetector:
        import onnxruntime as ort

        root = find_rfdetr(model_dir)
        if root is None:
            raise ModelFileError(
                f"Plate detector weights not found in {model_dir}. "
                "Run: python -m second_attempt.ghost.vision.download_models"
            )
        key = (str(root.resolve()), threads)
        if key in _sessions:
            return cls(*_sessions[key])
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or min(4, os.cpu_count() or 1)
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")  # other work shares these cores
        opts.log_severity_level = 3
        sessions = []
        for name in (FULL_ONNX, CROP_ONNX):
            verify_sha256(root / name)
            sessions.append(ort.InferenceSession(str(root / name), opts, providers=["CPUExecutionProvider"]))
        _sessions[key] = tuple(sessions)
        return cls(*sessions)

    def detect(self, bgr: np.ndarray, roi: Roi | None = None) -> list[PlateDetection]:
        h, w = bgr.shape[:2]
        x0, y0, x1, y1 = _clip_roi(roi, w, h) if roi else (0, 0, w, h)
        img = bgr[y0:y1, x0:x1]
        session = self.crop if roi else self.full
        inp = session.get_inputs()[0]
        out = session.run(["dets", "labels"], {inp.name: rfdetr_preprocess(img, int(inp.shape[2]))})
        return rfdetr_decode(out[0][0], out[1][0], x1 - x0, y1 - y0, x0, y0, self.threshold)


def find_rfdetr(model_dir: Path) -> Path | None:
    for root in (model_dir, model_dir / "rfdetr", model_dir / RFDETR_REPO.split("/")[1]):
        if all((root / n).is_file() for n in (FULL_ONNX, CROP_ONNX)):
            return root
    return None


_sessions: dict[tuple, tuple] = {}  # loading takes about a second; reuse within a process
_verified: set[tuple[str, int, int]] = set()


def verify_sha256(path: Path, want: str | None = None) -> None:
    want = want or RFDETR_SHA256[path.name]
    stat = path.stat()
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
    if key in _verified:
        return
    with path.open("rb") as f:
        got = hashlib.file_digest(f, "sha256").hexdigest()
    if got != want:
        raise ModelFileError(f"Checksum mismatch for {path.name}; delete it and download it again")
    _verified.add(key)


def get_detector(options: TrackOptions | None = None) -> PlateDetector:
    """Pretrained detector when its verified weights are present, otherwise the classical one."""
    options = options or TrackOptions()
    if options.detector == "classical":
        return ClassicalPlateDetector()
    if options.detector == "rfdetr":
        return RfDetrPlateDetector.from_dir(options.models)
    if find_rfdetr(options.models) is None:
        return ClassicalPlateDetector()
    try:
        return RfDetrPlateDetector.from_dir(options.models)
    except Exception as exc:  # damaged download or runtime: degrade, do not die
        log.warning("Pretrained plate detector unavailable, using the classical one: %s", exc)
        return ClassicalPlateDetector()
