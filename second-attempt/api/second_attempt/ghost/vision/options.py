from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


def default_model_dir() -> Path:
    env = os.environ.get("GHOST_MODEL_DIR")
    return Path(env).expanduser() if env else Path.home() / ".cache" / "second-attempt" / "models"


@dataclass
class TrackOptions:
    detector: Literal["auto", "rfdetr", "classical"] = "auto"
    pose: bool = True
    pose_stride: int = 2
    max_side: int = 960  # analysis resolution; outputs stay in full-resolution px
    compensate_camera: bool = True
    correct_perspective: bool = True
    model_dir: Path | None = field(default_factory=default_model_dir)

    @property
    def models(self) -> Path:
        return Path(self.model_dir) if self.model_dir is not None else default_model_dir()
