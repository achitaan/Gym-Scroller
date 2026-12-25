#!/usr/bin/env python3
"""Make the browser copy of the plate detector and measure how far it moved from the original.

    python scripts/quantise_plate.py [--check VIDEO ...]

Only the weights of matrix products become 8-bit integers; convolutions, normalisation and the box arithmetic stay in
float. The result is a derived work of ds-hub-sochi/barbell-near-plate-rfdetr (Apache-2.0).
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "models" / "plate_retry_576.onnx"
TARGET = ROOT / "web" / "public" / "models" / "plate_576.int8.onnx"
SAMPLES_PER_VIDEO = 8
MAX_BYTES = 40_000_000
MIN_SCORE = 0.5                 # the score at which the app accepts a detection


def quantise(source: Path, target: Path) -> None:
    import onnx
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from onnxruntime.quantization.shape_inference import quant_pre_process

    with tempfile.TemporaryDirectory() as scratch:
        prepared = Path(scratch) / "prepared.onnx"
        quant_pre_process(source, prepared, skip_symbolic_shape=True)
        graph = onnx.load(prepared).graph
        # Integer matrix products take rank-2 weights only; one folded constant in the decoder has four dimensions.
        higher = {t.name for t in graph.initializer if len(t.dims) != 2}
        unsupported = [n.name for n in graph.node if n.op_type == "MatMul" and n.input[1] in higher]
        partial = Path(scratch) / "quantised.onnx"
        quantize_dynamic(prepared, partial, weight_type=QuantType.QInt8, per_channel=True,
                         op_types_to_quantize=["MatMul", "Gemm"], nodes_to_exclude=unsupported)
        model = onnx.load(partial)
    model.producer_name = "second-attempt/quantise_plate, from ds-hub-sochi/barbell-near-plate-rfdetr (Apache-2.0)"
    target.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, target)


def frames(path: Path):
    import cv2

    video = cv2.VideoCapture(str(path))
    count = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
    wanted = {int(i) for i in np.linspace(0, count - 1, SAMPLES_PER_VIDEO)}
    for i in range(count):
        ok, image = video.read()
        if not ok:
            break
        if i in wanted:
            yield image


def check(target: Path, videos: list[Path]) -> None:
    import onnxruntime as ort

    from second_attempt.vision.detector import PlateDetector

    full, small = (ort.InferenceSession(str(p), providers=["CPUExecutionProvider"]) for p in (SOURCE, target))
    print(f"{'video':<28}{'frames':>7}{'both':>6}{'only full':>11}{'only 8-bit':>12}"
          f"{'centre px':>11}{'max':>7}{'radius %':>10}{'max':>7}{'score':>8}")
    for path in videos:
        n = both = lost = extra = 0
        centre, radius, score = [], [], []
        for image in frames(path):
            n += 1
            a, b = (next(iter(PlateDetector._run(s, 576, image, MIN_SCORE)), None) for s in (full, small))
            lost += a is not None and b is None
            extra += a is None and b is not None
            if a and b:
                both += 1
                centre.append(np.hypot(a.x - b.x, a.y - b.y))
                radius.append(100 * abs(b.radius / a.radius - 1))
                score.append(b.score - a.score)
        stats = (f"{np.median(centre):>11.2f}{max(centre):>7.2f}{np.median(radius):>10.2f}{max(radius):>7.2f}"
                 f"{np.mean(score):>+8.3f}" if both else "")
        print(f"{path.name:<28}{n:>7}{both:>6}{lost:>11}{extra:>12}{stats}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", nargs="*", type=Path, default=[], metavar="VIDEO")
    args = parser.parse_args()
    if not SOURCE.is_file():
        print("The full detector is missing. Run scripts/fetch_models.py first.", file=sys.stderr)
        return 1
    quantise(SOURCE, TARGET)
    if TARGET.stat().st_size > MAX_BYTES:
        print("The weights were not quantised; the result is too large to send to a phone.", file=sys.stderr)
        return 1
    print(f"{TARGET.relative_to(ROOT)}: {TARGET.stat().st_size} bytes ({TARGET.stat().st_size / 1e6:.1f} MB)")
    if args.check:
        check(TARGET, args.check)
    return 0


if __name__ == "__main__":
    sys.exit(main())
