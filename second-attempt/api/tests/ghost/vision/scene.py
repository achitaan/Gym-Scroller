"""Small private renderer with exact ground truth: textured rotating plate, decoy plate, post, pan, yaw."""

from __future__ import annotations

from fractions import Fraction

import av
import cv2
import numpy as np

SS = 2  # supersampling


def plate_texture(side: int = 400) -> np.ndarray:
    img = np.full((side, side, 3), 45, np.uint8)
    c = side // 2
    cv2.circle(img, (c, c), c - 2, (40, 40, 190), -1)
    cv2.circle(img, (c, c), int(c * 0.86), (30, 30, 150), 6)
    cv2.circle(img, (c, c), int(c * 0.35), (180, 180, 180), -1)
    cv2.circle(img, (c, c), int(c * 0.12), (40, 40, 40), -1)
    for a in (0, 120, 240):
        p = (int(c + 0.6 * c * np.cos(np.radians(a))), int(c + 0.6 * c * np.sin(np.radians(a))))
        cv2.circle(img, p, int(c * 0.1), (20, 20, 20), -1)
    cv2.putText(img, "25 KG", (int(c * 0.55), int(c * 0.45)), 0, 1.4, (240, 240, 240), 5)
    return img


def background(w: int, h: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = cv2.resize(
        rng.integers(70, 170, (h // 24, w // 24, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC
    )
    for _ in range(70):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        color = tuple(int(v) for v in rng.integers(30, 230, 3))
        cv2.rectangle(img, (x, y), (x + int(rng.integers(10, 60)), y + int(rng.integers(10, 60))), color, -1)
    return img


def lift_path(n: int, fps: float, top: float, bottom: float, x: float) -> np.ndarray:
    t = np.arange(n) / fps
    y = top + (bottom - top) * 0.5 * (1 - np.cos(2 * np.pi * t / 2.5))
    return np.column_stack([x + 6 * np.sin(2 * np.pi * t / 2.5), y])


def render(
    path,
    *,
    n=75,
    fps=30.0,
    size=(360, 640),
    r=48.0,
    yaw=0.0,
    spin=1.2,
    occlude=None,
    pan=0.0,
    times=None,
    decoy=True,
    post=False,
    seed=0,
) -> np.ndarray:
    """Write an H.264 clip; returns true plate centres (n,2) in image px. occlude=(first, last) frames."""
    w, h = size
    margin = 80
    bg = background((w + 2 * margin) * SS, (h + 2 * margin) * SS, seed)
    tex = plate_texture()
    world = lift_path(n, fps, 0.3 * h, 0.68 * h, 0.5 * w)
    truth = np.zeros((n, 2))
    base = Fraction(1, 90000)
    times = np.arange(n) / fps if times is None else times
    rng = np.random.default_rng(seed + 1)
    if decoy:
        _paste(bg, tex, (0.14 * w + margin) * SS, (0.8 * h + margin) * SS, 0.9 * r * SS, 1.0, 0.4)
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=Fraction(fps).limit_denominator(1001))
        cc = stream.codec_context
        cc.width, cc.height, cc.pix_fmt, cc.time_base = w, h, "yuv420p", base
        cc.options = {"crf": "16", "preset": "veryfast", "bf": "0"}
        for i in range(n):
            img = bg.copy()
            cx, cy = world[i]
            _paste(
                img,
                tex,
                (cx + margin) * SS,
                (cy + margin) * SS,
                r * SS,
                np.cos(np.radians(yaw)),
                spin * i / fps,
            )
            if post:
                x0 = int((0.5 * w + 0.3 * r + margin) * SS)
                cv2.rectangle(img, (x0, 0), (x0 + 14 * SS, img.shape[0]), (60, 90, 120), -1)
            dx, dy = pan * np.sin(2 * np.pi * i / n), 0.4 * pan * np.sin(4 * np.pi * i / n)
            m = np.array([[1 / SS, 0, -margin + dx], [0, 1 / SS, -margin + dy]])
            # centre convention: supersampled px (u + .5) / SS - .5
            m[:, 2] += 0.5 / SS - 0.5
            frame = cv2.warpAffine(cv2.GaussianBlur(img, (3, 3), 0.8), m, (w, h), flags=cv2.INTER_AREA)
            truth[i] = [
                (world[i, 0] + margin) + 0.5 / SS - 0.5 - margin + dx,
                (world[i, 1] + margin) + 0.5 / SS - 0.5 - margin + dy,
            ]
            if occlude and occlude[0] <= i <= occlude[1]:
                x, y = truth[i]
                cv2.rectangle(
                    frame,
                    (int(x - 1.4 * r), int(y - 2 * r)),
                    (int(x + 1.4 * r), int(y + 2 * r)),
                    (90, 110, 95),
                    -1,
                )
            frame = np.clip(frame + rng.normal(0, 2.0, frame.shape), 0, 255).astype(np.uint8)
            vf = av.VideoFrame.from_ndarray(frame, format="bgr24")
            vf.pts, vf.time_base = round(float(times[i]) / base), base
            out.mux(stream.encode(vf))
        out.mux(stream.encode())
    return truth


def _paste(img, tex, cx, cy, r, squash, angle) -> None:
    k = r / (tex.shape[0] / 2)
    ca, sa = np.cos(angle), np.sin(angle)
    m = np.array([[squash * k * ca, -squash * k * sa, 0], [k * sa, k * ca, 0]])
    c = (tex.shape[0] - 1) / 2
    m[:, 2] = np.array([cx, cy]) - m[:, :2] @ np.array([c, c])
    side = (img.shape[1], img.shape[0])
    mask = np.zeros(tex.shape[:2], np.float32)
    cv2.circle(mask, (tex.shape[0] // 2, tex.shape[0] // 2), tex.shape[0] // 2 - 2, 1.0, -1)
    a = cv2.warpAffine(mask, m, side)[..., None]
    img[:] = (cv2.warpAffine(tex, m, side) * a + img * (1 - a)).astype(np.uint8)
