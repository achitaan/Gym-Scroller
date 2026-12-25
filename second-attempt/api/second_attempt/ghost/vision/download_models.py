"""Fetch the plate detector and the pose model: python -m second_attempt.ghost.vision.download_models"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

from .detectors import CROP_ONNX, FULL_ONNX, RFDETR_REPO, verify_sha256
from .options import default_model_dir
from .pose import POSE_FILE, POSE_URL

HF = f"https://huggingface.co/{RFDETR_REPO}/resolve/main"


def fetch(url: str, dest: Path, check=None) -> None:
    """Download next to ``dest``, verify, then move into place: a bad file never gets the final name."""
    tmp = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        if check:
            check(tmp)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    from .detectors import RFDETR_SHA256

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", type=Path, default=default_model_dir())
    ap.add_argument("--only", choices=["plate", "pose"])
    args = ap.parse_args(argv)
    args.dir.mkdir(parents=True, exist_ok=True)
    failed = []
    if args.only != "pose":
        for name in (FULL_ONNX, CROP_ONNX):
            dest = args.dir / name
            try:
                if dest.is_file():
                    verify_sha256(dest)
                else:
                    print(f"plate detector: {name} (about 120 MB) ...", flush=True)
                    fetch(f"{HF}/{name}", dest, lambda p, n=name: verify_sha256(p, RFDETR_SHA256[n]))
            except Exception as exc:
                failed.append(f"{name}: {exc}")
    if args.only != "plate" and not (args.dir / POSE_FILE).is_file():
        try:
            print(f"pose: {POSE_FILE} (about 9 MB) ...", flush=True)
            fetch(POSE_URL, args.dir / POSE_FILE)
        except Exception as exc:
            failed.append(f"{POSE_FILE}: {exc}")
    for f in failed:
        print("FAILED", f, file=sys.stderr)
    print("Models in", args.dir)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
