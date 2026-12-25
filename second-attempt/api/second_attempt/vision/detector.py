"""Near-plate detector: RF-DETR exported to ONNX (Apache-2.0, ds-hub-sochi/barbell-near-plate-rfdetr)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

FIND_MODEL = "plate_retry_576.onnx"     # whole frame
CROP_MODEL = "plate_320.onnx"           # crop around the last known position
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
MIN_ASPECT = 0.6                        # a plate seen from more than ~50 degrees off side view is not measurable


@dataclass(frozen=True)
class Detection:
    x: float
    y: float
    width: float
    height: float
    score: float

    @property
    def radius(self) -> float:
        """Yaw only narrows the box, so the longer side carries the diameter."""
        return max(self.width, self.height) / 2


def models_available(model_dir: str | Path) -> bool:
    return all((Path(model_dir) / name).is_file() for name in (FIND_MODEL, CROP_MODEL))


class PlateDetector:
    def __init__(self, model_dir: str | Path, threads: int = 0) -> None:
        import onnxruntime as ort

        if not models_available(model_dir):
            raise FileNotFoundError("Plate detector models are missing. Run scripts/fetch_models.py.")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self._find, self._crop = (
            ort.InferenceSession(str(Path(model_dir) / name), options, providers=["CPUExecutionProvider"])
            for name in (FIND_MODEL, CROP_MODEL))

    def find(self, image: np.ndarray, min_score: float) -> list[Detection]:
        return self._run(self._find, 576, image, min_score)

    def near(self, image: np.ndarray, x: float, y: float, radius: float, min_score: float) -> list[Detection]:
        """Search a window of 2.5 diameters, the framing the crop model was trained on."""
        height, width = image.shape[:2]
        side = min(max(16, round(5 * radius)), width, height)
        left = int(np.clip(round(x - side / 2), 0, width - side))
        top = int(np.clip(round(y - side / 2), 0, height - side))
        found = self._run(self._crop, 320, image[top:top + side, left:left + side], min_score)
        return [Detection(d.x + left, d.y + top, d.width, d.height, d.score) for d in found]

    @staticmethod
    def _run(session, size: int, image: np.ndarray, min_score: float) -> list[Detection]:
        height, width = image.shape[:2]
        rgb = cv2.cvtColor(cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        tensor = ((rgb.astype(np.float32) / 255 - MEAN) / STD).transpose(2, 0, 1)[None]
        boxes, logits = session.run(["dets", "labels"], {"input": tensor})
        scores = 1 / (1 + np.exp(-logits[0, :, 0]))
        found = []
        for i in np.argsort(-scores):
            if scores[i] < min_score:
                break
            cx, cy, w, h = (float(v) for v in boxes[0, i] * [width, height, width, height])
            if min(w, h) < MIN_ASPECT * max(w, h):
                continue
            if any(np.hypot(cx - d.x, cy - d.y) < 0.5 * d.radius for d in found):
                continue
            found.append(Detection(cx, cy, w, h, float(scores[i])))
        return found
