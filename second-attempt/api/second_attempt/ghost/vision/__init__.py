"""Single-camera barbell plate tracking. Public surface of the vision package."""

from .decode import probe_video
from .detectors import PlateDetection, PlateDetector, get_detector
from .options import TrackOptions
from .pipeline import track_video

__all__ = ["PlateDetection", "PlateDetector", "TrackOptions", "get_detector", "probe_video", "track_video"]
