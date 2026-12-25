"""Download the server-side barbell detector into models/. Safe to run repeatedly.

    python scripts/fetch_models.py [--dir models]

The revision and the checksums are pinned; a file that does not match is discarded.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

REVISION = "10f03bf3c4283817742b230035939edd10c83948"
BASE = f"https://huggingface.co/ds-hub-sochi/barbell-near-plate-rfdetr/resolve/{REVISION}"
SHA256 = {
    "plate_320.onnx": "29e5a645023f759832cd256f72f8f11e92df6674e662677310bfd46bd8071f7f",
    "plate_retry_576.onnx": "01800f59a2c1adb3e00688d61ab8ea2f9db9c3864155c9cdae04de04ce245930",
}


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fetch(name: str, directory: Path) -> None:
    target = directory / name
    if target.exists() and digest(target) == SHA256[name]:
        print(f"{name}: already present")
        return
    partial = target.with_suffix(".partial")
    try:
        with urllib.request.urlopen(f"{BASE}/{name}", timeout=60) as response, partial.open("wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        if digest(partial) != SHA256[name]:
            raise RuntimeError(f"{name}: checksum mismatch, file discarded")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    print(f"{name}: downloaded and verified")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path(__file__).resolve().parent.parent / "models")
    directory = parser.parse_args().dir
    directory.mkdir(parents=True, exist_ok=True)
    try:
        for name in SHA256:
            fetch(name, directory)
    except (OSError, RuntimeError) as error:
        print(f"Could not fetch models: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
