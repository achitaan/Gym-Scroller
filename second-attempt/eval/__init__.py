"""Reproducible evaluation of tracking and analysis against known ground truth."""
import sys
from pathlib import Path

# The motion simulator lives with the API tests; run from the project root it needs api/ on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
