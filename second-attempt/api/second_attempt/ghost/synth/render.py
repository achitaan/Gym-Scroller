"""Render a synthetic lift to an H.264 clip with exact truth.

Real pinhole geometry: the bar moves in the sagittal plane z = 0 (the front face of the near plate), the
camera orbits that plane by ``yaw_deg``. The plate is a texture warped by the exact homography, so its
true projected centre is known to numerical precision. Camera shake is a 2-D similarity applied last;
``truth.camera[i]`` maps shake-free pixels to delivered pixels.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

from second_attempt.contracts import Lift
from second_attempt.ghost.synth.trajectories import (
    PLATE_R_M,
    SynthRep,
    SynthTruth,
    _frame_times,
    _landmarks,
    _sample_truth,
    _timeline,
    lifter_joints,
)

SS = 4  # fractional bits for cv2 sub-pixel drawing
COLORS = {  # BGR, IPF colours
    25: (38, 34, 190),
    20: (165, 78, 28),
    15: (30, 180, 225),
    10: (70, 130, 40),
    45: (46, 44, 44),
}


class _Camera:
    def __init__(self, size, lift: Lift, yaw_deg: float, distance: float = 3.4):
        self.w, self.h = size
        self.psi = np.deg2rad(yaw_deg)
        self.d = distance
        bench = lift is Lift.bench
        self.px_per_m = min(self.w / (1.9 if not bench else 2.05), self.h / 2.15)
        self.f = self.px_per_m * distance
        self.cx_m = -0.33 if bench else -0.08
        self.cam_h = 1.0
        # put the floor under the bar near the bottom of the frame
        floor = min(self.h * 0.93, self.h / 2 + 1.0 * self.px_per_m)
        self.py = floor - self.cam_h * self.px_per_m

    def __call__(self, p) -> np.ndarray:
        """(…, 3) world metres (x right, y up, z toward the camera) -> (…, 2) px."""
        p = np.asarray(p, float)
        s, c = np.sin(self.psi), np.cos(self.psi)
        q = p - np.array([self.cx_m, self.cam_h, 0.0])
        right = q[..., 0] * c - q[..., 2] * s
        depth = np.maximum(self.d - (q[..., 0] * s + q[..., 2] * c), 0.3)
        return np.stack([self.w / 2 + self.f * right / depth, self.py - self.f * q[..., 1] / depth], -1)


def _plate_texture(kg: int, rng, px: int = 512) -> np.ndarray:
    """BGRA disc: rim, lettering, holes, steel hub. Features off-axis so rotation is visible."""
    im = np.zeros((px, px, 4), np.uint8)
    c = (px // 2, px // 2)
    R = px // 2 - 4
    base = np.array(COLORS.get(kg, COLORS[45]), float)

    def col(k):
        return (*[int(v) for v in np.clip(base * k, 0, 255)], 255)

    def disc(r, k):
        cv2.circle(im, c, int(r), k if isinstance(k, tuple) else col(k), -1, cv2.LINE_AA)

    disc(R, 0.62)
    disc(R * 0.975, 1.12)
    disc(R * 0.86, 0.72)
    disc(R * 0.845, 0.95)
    disc(R * 0.44, 0.65)
    disc(R * 0.42, 1.05)
    for a in (90, 210, 330):  # grip holes
        p = (c[0] + R * 0.60 * np.cos(np.deg2rad(a + 30)), c[1] + R * 0.60 * np.sin(np.deg2rad(a + 30)))
        q = tuple(int(v) for v in p)
        cv2.ellipse(im, q, (int(R * 0.17), int(R * 0.075)), a + 120, 0, 360, col(0.5), -1, cv2.LINE_AA)
        cv2.ellipse(
            im, q, (int(R * 0.15), int(R * 0.058)), a + 120, 0, 360, (22, 20, 20, 255), -1, cv2.LINE_AA
        )
    white = (232, 236, 238, 255)

    def letters(text, radius, start, step, scale):
        nonlocal im
        for i, ch in enumerate(text):
            layer = np.zeros_like(im)
            (tw, th), _ = cv2.getTextSize(ch, cv2.FONT_HERSHEY_DUPLEX, scale, 3)
            cv2.putText(
                layer,
                ch,
                (c[0] - tw // 2, int(c[1] - radius + th / 2)),
                cv2.FONT_HERSHEY_DUPLEX,
                scale,
                white,
                3,
                cv2.LINE_AA,
            )
            layer = cv2.warpAffine(layer, cv2.getRotationMatrix2D(c, -(start + i * step), 1), (px, px))
            a = layer[..., 3:] / 255.0
            im[..., :3] = (im[..., :3] * (1 - a) + layer[..., :3] * a).astype(np.uint8)

    letters("BARBELL CO", R * 0.70, -52, 11.5, 1.05)
    letters(f"{kg} KG", R * 0.70, 160, 12, 1.15)
    disc(R * 0.20, (120, 124, 128, 255))
    disc(R * 0.175, (176, 180, 184, 255))
    disc(R * 0.125, (62, 62, 64, 255))
    yy, xx = np.mgrid[:px, :px]
    light = 1.10 - 0.32 * (yy / px) + 0.10 * np.cos(2 * np.arctan2(yy - c[1], xx - c[0]) + 0.8)
    grain = rng.normal(1, 0.02, (px, px))
    im[..., :3] = np.clip(im[..., :3] * (light * grain)[..., None], 0, 255)
    return im


def _disc_h(cam, x, y, z, r, theta, px) -> np.ndarray:
    k = r / (px / 2 - 4)
    src = np.array([[0, 0], [px, 0], [px, px], [0, px]], np.float32)
    u = (src - px / 2) * k
    c, s = np.cos(theta), np.sin(theta)
    X = np.stack([x + u[:, 0] * c + u[:, 1] * s, y + u[:, 0] * s - u[:, 1] * c, np.full(4, z)], 1)
    # pixel centres sit at integer coordinates
    return cv2.getPerspectiveTransform((src - 0.5).astype(np.float32), cam(X).astype(np.float32))


def _paste(
    img: np.ndarray, tex: np.ndarray, Hs: Sequence[np.ndarray], gain: float = 1.0, shrink: int = 1
) -> None:
    """Alpha-composite tex under each homography, averaged (motion blur). In-place, ROI only."""
    px = tex.shape[0]
    pts = np.concatenate(
        [
            cv2.perspectiveTransform(
                np.array([[[0, 0], [px, 0], [px, px], [0, px]]], np.float32), H.astype(np.float32)
            )[0]
            for H in Hs
        ]
    )
    x0, y0 = np.maximum(np.floor(pts.min(0)).astype(int) - 2, 0)
    x1, y1 = np.minimum(np.ceil(pts.max(0)).astype(int) + 3, [img.shape[1], img.shape[0]])
    if x1 <= x0 or y1 <= y0:
        return
    T = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], float)
    acc = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
    pre = tex.astype(np.float32)
    pre[..., :3] *= pre[..., 3:] / 255.0
    for H in Hs:  # 2x supersample then area average: clean edges
        S = np.diag([2.0, 2.0, 1.0])
        S[0, 2] = S[1, 2] = 0.5
        big = cv2.warpPerspective(pre, S @ T @ H, ((x1 - x0) * 2, (y1 - y0) * 2), flags=cv2.INTER_LINEAR)
        acc += cv2.resize(big, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
    acc /= len(Hs)
    a = acc[..., 3:] / 255.0
    roi = img[y0:y1, x0:x1]
    roi[:] = np.clip(roi * (1 - a) + acc[..., :3] * gain, 0, 255).astype(np.uint8)


def _limb(img, p, q, rp, rq, color) -> None:
    """Tapered capsule with a soft highlight."""
    p, q = np.asarray(p, float), np.asarray(q, float)
    d = q - p
    n = np.array([-d[1], d[0]]) / max(np.linalg.norm(d), 1e-6)
    if n[1] > 0:
        n = -n  # highlight side faces up
    for k, (f, off) in enumerate(((1.0, 0.0), (0.72, 0.18), (0.40, 0.34))):
        col = tuple(int(min(255, c * (0.72 + 0.22 * k))) for c in color)
        a, b = p + n * rp * off, q + n * rq * off
        ra, rb = rp * f, rq * f
        poly = np.array([a + n * ra, b + n * rb, b - n * rb, a - n * ra])
        cv2.fillConvexPoly(img, np.round(poly * 2**SS).astype(np.int32), col, cv2.LINE_AA, SS)
        for c_, r_ in ((a, ra), (b, rb)):
            cv2.circle(
                img, tuple(int(v) for v in np.round(c_ * 2**SS)), int(r_ * 2**SS), col, -1, cv2.LINE_AA, SS
            )


def _quad(img, cam, corners, color) -> None:
    cv2.fillConvexPoly(
        img, np.round(cam(np.array(corners, float)) * 2**SS).astype(np.int32), color, cv2.LINE_AA, SS
    )


def _box_post(img, cam, x, z, w, y0, y1, color) -> None:
    dark = tuple(int(c * 0.55) for c in color)
    _quad(
        img,
        cam,
        [(x - w / 2, y0, z - w), (x - w / 2, y1, z - w), (x + w / 2, y1, z - w), (x + w / 2, y0, z - w)],
        dark,
    )
    _quad(img, cam, [(x - w / 2, y0, z), (x - w / 2, y1, z), (x + w / 2, y1, z), (x + w / 2, y0, z)], color)


def _background(cam: _Camera, lift: Lift, decoys: bool, rng) -> np.ndarray:
    w, h = cam.w, cam.h
    img = np.zeros((h, w, 3), np.uint8)
    zw = -3.0
    # wall: dark, brick-ish panels, light pool
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    glow = np.exp(-(((xx - w * 0.55) / (0.75 * w)) ** 2 + ((yy - h * 0.18) / (0.45 * h)) ** 2))
    img[:] = np.clip(np.array([44, 40, 40]) + glow[..., None] * np.array([34, 42, 52]), 0, 255)
    for k in range(-9, 10):
        a, b = cam([(k * 0.8, 0, zw), (k * 0.8, 4.5, zw)])
        cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (34, 32, 32), 2, cv2.LINE_AA)
    for y in (0.95, 2.3):
        a, b = cam([(-9, y, zw), (9, y, zw)])
        cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (34, 32, 32), 2, cv2.LINE_AA)
    _quad(img, cam, [(-9, 2.52, zw), (-9, 2.57, zw), (9, 2.57, zw), (9, 2.52, zw)], (120, 190, 240))
    # floor: warm planks through the exact floor homography
    n, m = 700, 900
    tex = np.zeros((m, n, 3), np.float32)
    for j in range(0, m, 30):
        tone = rng.uniform(0.82, 1.08)
        tex[j : j + 30] = np.array([70, 112, 158]) * tone
        tex[j : j + 1] *= 0.55
        cut = int(rng.integers(0, n))
        tex[j : j + 30, cut : cut + 2] *= 0.6
    streak = cv2.GaussianBlur(rng.normal(0, 1, (m, n)).astype(np.float32), (0, 0), sigmaX=22, sigmaY=0.7)
    tex *= (1 + 2.0 * streak)[..., None]
    zn = min(2.0, cam.d - 0.8)
    X = np.array([(-6, 0, zw), (6, 0, zw), (6, 0, zn), (-6, 0, zn)], float)
    if abs(cam.psi) < 1.2:
        H = cv2.getPerspectiveTransform(
            np.array([[0, 0], [n, 0], [n, m], [0, m]], np.float32), cam(X).astype(np.float32)
        )
        fl = cv2.warpPerspective(np.clip(tex, 0, 255), H, (w, h), flags=cv2.INTER_LINEAR)
        mask = cv2.warpPerspective(np.ones((m, n), np.float32), H, (w, h))[..., None]
        # below the near edge of the texture keep extending the last colour
        img[:] = np.clip(img * (1 - mask) + fl * mask, 0, 255)
        hor = int(cam([(cam.cx_m, 0, zw)])[0][1])
        rest = (mask[..., 0] < 0.5) & (yy > hor + 30)
        img[rest] = (56, 90, 128)
    _quad(
        img,
        cam,
        [(-9, 0, zw + 0.01), (-9, 0.12, zw + 0.01), (9, 0.12, zw + 0.01), (9, 0, zw + 0.01)],
        (24, 24, 26),
    )
    # rubber platform
    _quad(
        img,
        cam,
        [(-1.5, 0.003, -1.9), (1.4, 0.003, -1.9), (1.4, 0.003, 0.35), (-1.5, 0.003, 0.35)],
        (40, 38, 38),
    )
    _quad(
        img,
        cam,
        [(-0.95, 0.004, -1.35), (0.85, 0.004, -1.35), (0.85, 0.004, -0.15), (-0.95, 0.004, -0.15)],
        (74, 112, 150),
    )
    if decoys:  # storage tree with plates, partly in frame
        for x in (-0.75, 0.62):
            _box_post(img, cam, x, -2.5, 0.07, 0, 1.55, (58, 54, 52))
        for x, y, kg, r in (
            (-0.75, 0.42, 20, 0.225),
            (0.62, 0.36, 25, 0.225),
            (0.62, 0.95, 15, 0.2),
            (-0.75, 1.02, 10, 0.165),
            (0.62, 1.42, 45, 0.14),
        ):
            t = _plate_texture(kg, rng)
            _paste(img, t, [_disc_h(cam, x, y, -2.45, r, rng.uniform(0, 6), 512)], gain=0.62)
        # dumbbell shelf
        _quad(
            img, cam, [(1.1, 0.5, -2.7), (1.1, 0.56, -2.7), (3.2, 0.56, -2.7), (3.2, 0.5, -2.7)], (52, 50, 50)
        )
        for k in range(8):
            p = cam((1.2 + 0.24 * k, 0.64, -2.7))
            cv2.circle(
                img,
                tuple(int(v) for v in p),
                int(0.075 * cam.f / (cam.d + 2.7)),
                (30, 28, 28),
                -1,
                cv2.LINE_AA,
            )
    img = cv2.GaussianBlur(img, (0, 0), 1.6)  # slight depth of field
    if lift is not Lift.deadlift:  # power rack behind the lifter, uprights not in the bar path
        for z in (-1.55,):
            for x in (0.55, -0.95) if lift is Lift.squat else (0.42,):
                _box_post(img, cam, x, z, 0.075, 0, 2.3 if lift is Lift.squat else 1.25, (52, 60, 172))
        if lift is Lift.squat:
            _quad(
                img,
                cam,
                [(-1.0, 2.22, -1.55), (-1.0, 2.3, -1.55), (0.6, 2.3, -1.55), (0.6, 2.22, -1.55)],
                (46, 54, 158),
            )
    if lift is Lift.bench:
        _box_post(img, cam, -0.45, -0.72, 0.07, 0, 0.36, (44, 42, 42))
        _box_post(img, cam, 0.22, -0.72, 0.07, 0, 0.36, (44, 42, 42))
        _limb(
            img,
            cam((-0.72, 0.37, -0.6)),
            cam((0.33, 0.37, -0.6)),
            0.055 * cam.px_per_m * 0.85,
            0.055 * cam.px_per_m * 0.85,
            (54, 50, 48),
        )
    v = 1 - 0.28 * (((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / 2
    return np.clip(img * v[..., None], 0, 255).astype(np.uint8)


def _lifter(img, cam, lift, x, h, depth, near: bool) -> None:
    j = lifter_joints(lift, x, h, depth)
    z = -0.50 if near else -0.86
    g = 1.0 if near else 0.62
    skin = tuple(c * g for c in (112, 148, 196))
    suit = tuple(c * g for c in (92, 58, 40))
    shoe = tuple(c * g for c in (210, 214, 216))
    sock = tuple(c * g for c in (52, 50, 160))

    def P(k):
        return cam((*j[k], z))

    s = cam.f / (cam.d - z * np.cos(cam.psi))  # px per metre at this depth

    def L(a, b, ra, rb, c):
        _limb(img, P(a), P(b), ra * s, rb * s, c)

    if near and lift is not Lift.bench:
        mid = [(j["shoulder"] * 0.97 + j["hip"] * 0.03), (j["hip"])]
        c0 = [cam((*m, -0.68)) for m in mid]
        _limb(img, c0[0], c0[1], 0.125 * s, 0.125 * s, suit)
    if near:
        hd = cam((*j["head"], -0.68))
        nk = cam((*((j["shoulder"] + j["head"]) / 2), -0.68))
        _limb(img, cam((*j["shoulder"], -0.68)), nk, 0.062 * s, 0.055 * s, skin)
        _limb(img, hd - [0, 0.02 * s], hd + [0, 0.035 * s], 0.098 * s, 0.088 * s, skin)
        _limb(
            img, hd + [-0.03 * s, -0.055 * s], hd + [0.02 * s, -0.065 * s], 0.078 * s, 0.07 * s, (34, 38, 48)
        )
    if near and lift is Lift.bench:
        _limb(img, cam((*j["shoulder"], -0.68)), cam((*j["hip"], -0.68)), 0.135 * s, 0.11 * s, suit)
    L("hip", "knee", 0.098, 0.068, suit)
    L("knee", "ankle", 0.062, 0.042, skin)
    _limb(img, P("ankle") * 0.55 + P("knee") * 0.45, P("ankle"), 0.052 * s, 0.044 * s, sock)
    heel = cam((j["ankle"][0] - 0.05, max(j["ankle"][1] - 0.045, 0.04), z))
    _limb(img, heel, cam((j["toe"][0], max(j["toe"][1], 0.035), z)), 0.042 * s, 0.032 * s, shoe)
    L("shoulder", "elbow", 0.058, 0.045, skin)
    L("elbow", "wrist", 0.043, 0.032, skin)
    _limb(img, P("wrist"), P("wrist") + [0, 1], 0.045 * s, 0.045 * s, skin)


def _passer(img, cam, x, mask=None) -> None:
    """Somebody walking between camera and plate."""
    z = 0.75
    s = cam.f / (cam.d - z)

    def P(dx, y):
        return cam((x + dx, y, z))

    limbs = [
        ((-0.02, 0.85), (0.16, 0.45), 0.10, 0.07, (52, 46, 44)),
        ((0.16, 0.45), (0.12, 0.06), 0.07, 0.05, (52, 46, 44)),
        ((0.0, 0.85), (-0.16, 0.46), 0.10, 0.07, (44, 40, 38)),
        ((-0.16, 0.46), (-0.30, 0.1), 0.07, 0.05, (44, 40, 38)),
        ((0, 1.42), (0, 0.88), 0.20, 0.17, (96, 98, 92)),
        ((-0.02, 1.42), (-0.10, 1.12), 0.07, 0.055, (90, 92, 88)),
        ((-0.10, 1.12), (0.06, 0.92), 0.05, 0.04, (104, 140, 190)),
        ((0.02, 1.60), (0.02, 1.68), 0.10, 0.10, (104, 140, 190)),
        ((0, 1.70), (0, 1.72), 0.10, 0.09, (30, 32, 40)),
    ]
    for a, b, ra, rb, c in limbs:
        _limb(img, P(*a), P(*b), ra * s, rb * s, c)
        if mask is not None:
            _limb(mask, P(*a), P(*b), ra * s, rb * s, (300, 300, 300))


def _shake(t, amp_px, pan_px, rot_deg, size, rng) -> np.ndarray:
    n = t.size
    A = np.zeros((n, 2, 3))
    sig = np.zeros((n, 3))
    if amp_px or rot_deg:
        for k in range(3):
            for f in (0.35, 0.9, 1.9, 4.1):
                sig[:, k] += np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) / (1 + f)
            sig[:, k] /= max(np.abs(sig[:, k]).max(), 1e-9)
    dx = sig[:, 0] * amp_px + pan_px * np.sin(np.pi * (t / max(t[-1], 1e-6) - 0.5))
    dy = sig[:, 1] * amp_px
    th = np.deg2rad(sig[:, 2] * rot_deg)
    c = np.array([size[0] / 2, size[1] / 2])
    for i in range(n):
        R = np.array([[np.cos(th[i]), -np.sin(th[i])], [np.sin(th[i]), np.cos(th[i])]])
        A[i, :, :2] = R
        A[i, :, 2] = c - R @ c + [dx[i], dy[i]]
    return A


def render_video(
    truth_or_reps: SynthTruth | SynthRep | Sequence[SynthRep],
    path: str | Path,
    *,
    size: tuple[int, int] = (720, 1280),
    fps: float = 30,
    yaw_deg: float = 0.0,
    shake_px: float = 1.5,
    pan_px: float = 0.0,
    rotation_deg: float | None = None,
    occlusions: Sequence[tuple[float, float]] = (),
    noise: float = 3.0,
    motion_blur: bool = True,
    decoys: bool = True,
    plate_kg: int = 25,
    brightness: float = 1.0,
    crf: int = 23,
    lead_s: float = 0.6,
    gap_s: float = 0.5,
    tail_s: float = 0.4,
    seed: int = 0,
) -> SynthTruth:
    """Render to H.264 mp4 and return per-frame truth in delivered pixels.

    ``occlusions``: (start_s, end_s) windows during which a person walks in front of the plate and hides
    its centre. ``truth.occluded`` is computed from the rendered mask, not from the request.
    ``truth.plate_px`` is the projection of the disc centre (at yaw this is not exactly the ellipse
    centre: the difference is < 1 % of the diameter at 45 degrees here).
    """
    rng = np.random.default_rng(seed)
    w, h = size
    if w % 2 or h % 2:
        raise ValueError("size must be even for H.264")
    if isinstance(truth_or_reps, SynthTruth):
        src = truth_or_reps
        lift, t, fps = src.lift, src.t, src.fps
        cam = _Camera(size, lift, yaw_deg)
        tr = SynthTruth(
            **{
                **src.__dict__,
                "size": size,
                "px_per_m": cam.px_per_m,
                "pose_px": [],
                "camera": src.camera.copy(),
                "occluded": np.zeros(t.size, bool),
            }
        )
    else:
        reps = [truth_or_reps] if isinstance(truth_or_reps, SynthRep) else list(truth_or_reps)
        lift = reps[0].lift
        cam = _Camera(size, lift, yaw_deg)
        tg, xg, hg, truth_reps = _timeline(reps, lead_s, gap_s, tail_s)
        t = _frame_times(tg[-1], fps, False, rng)
        tr = _sample_truth(reps, t, (tg, xg, hg), truth_reps, fps, size, cam.px_per_m)
    n = t.size
    tr.yaw_deg = yaw_deg
    rot = shake_px * 0.03 if rotation_deg is None else rotation_deg
    tr.camera = _shake(t, shake_px, pan_px, rot, size, rng)
    tr.stable_px = cam(np.stack([tr.x, tr.bar_height, np.zeros(n)], 1))
    tr.plate_px = np.einsum("nij,nj->ni", tr.camera, np.column_stack([tr.stable_px, np.ones(n)]))
    ang = np.linspace(0, 2 * np.pi, 181)
    rim = cam(
        np.stack(
            [
                tr.x[:, None] + PLATE_R_M * np.cos(ang),
                tr.bar_height[:, None] + PLATE_R_M * np.sin(ang),
                np.zeros((n, ang.size)),
            ],
            -1,
        )
    )
    tr.radius_px = np.ptp(rim, axis=1) / 2

    bg = _background(cam, lift, decoys, rng)
    tex = _plate_texture(plate_kg, rng)
    # match texture resolution to the delivered size so warping does not alias
    tex_px = int(np.clip(2 ** np.ceil(np.log2(4 * tr.radius_px.max())), 128, 512))
    if tex_px != 512:
        tex = cv2.resize(tex, (tex_px, tex_px), interpolation=cv2.INTER_AREA)
    back = tex.copy()
    back[..., :3] = (back[..., :3] * 0.35).astype(np.uint8)
    rom = max(float(np.ptp(tr.y)), 1e-6)
    theta = 0.5 * np.sin(2 * np.pi * 0.11 * t + rng.uniform(0, 6)) + 0.35 * tr.y / rom
    grain = rng.normal(0, 1, (h + 64, w + 64, 1)) + 0.5 * rng.normal(0, 1, (h + 64, w + 64, 3))
    grain = (cv2.GaussianBlur(grain, (0, 0), 0.6) * noise * 1.8).astype(np.float32)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{w}x{h}",
        "-r",
        f"{fps:g}",
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-g",
        "12",
        "-threads",
        "2",
        "-movflags",
        "+faststart",
        str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    exposure = 0.4 / fps
    try:
        for i in range(n):
            img = bg.copy()
            x, y = float(tr.x[i]), float(tr.bar_height[i])
            depth = float(np.clip(1 - tr.y[i] / rom, 0, 1))
            lm = _landmarks(lifter_joints(lift, x, y, depth))
            lz = np.where(np.arange(33) % 2 == 1, -0.86, -0.50)
            lz[:11] = -0.68
            lpx = cam(np.column_stack([lm, lz]))
            lpx = lpx @ tr.camera[i][:, :2].T + tr.camera[i][:, 2]
            tr.pose_px.append(np.column_stack([lpx, np.ones(33)]))
            # contact shadow, far plate, far limbs, bar, near limbs, near plate, sleeve
            sh = img[int(cam((0, 0, 0))[1]) - 40 :, :]
            c0 = cam((x, 0.0, 0)) - [0, img.shape[0] - sh.shape[0]]
            soft = np.zeros(sh.shape[:2], np.float32)
            cv2.ellipse(
                soft,
                (int(c0[0]), int(c0[1])),
                (int(0.26 * cam.px_per_m), int(0.05 * cam.px_per_m)),
                0,
                0,
                360,
                0.45 if y < 0.6 else 0.25,
                -1,
                cv2.LINE_AA,
            )
            soft = cv2.blur(soft, (21, 21))[..., None]
            sh[:] = (sh * (1 - soft)).astype(np.uint8)
            _paste(img, back, [_disc_h(cam, x, y, -1.36, PLATE_R_M, 0.0, tex_px)])
            _lifter(img, cam, lift, x, y, depth, near=False)
            rb = 0.016 * cam.px_per_m
            if lift is Lift.squat:  # the bar lies on the back, in front of the far arm only
                _limb(img, cam((x, y, -1.36)), cam((x, y, -0.05)), rb, rb, (150, 152, 156))
                _lifter(img, cam, lift, x, y, depth, near=True)
            else:
                _lifter(img, cam, lift, x, y, depth, near=True)
                _limb(img, cam((x, y, -1.36)), cam((x, y, -0.05)), rb, rb, (150, 152, 156))
            _paste(img, back, [_disc_h(cam, x, y, -0.055, PLATE_R_M, 0.0, tex_px)])
            smear = np.hypot(tr.vx[i], tr.vy[i]) * exposure * cam.px_per_m
            sub = (-0.5, 0.0, 0.5) if motion_blur and smear > 0.8 else (0.0,)
            _paste(
                img,
                tex,
                [
                    _disc_h(
                        cam,
                        x + tr.vx[i] * u * exposure,
                        y + tr.vy[i] * u * exposure,
                        0.0,
                        PLATE_R_M,
                        theta[i],
                        tex_px,
                    )
                    for u in sub
                ],
            )
            _limb(
                img,
                cam((x, y, 0.0)),
                cam((x, y, 0.16)),
                0.026 * cam.px_per_m,
                0.027 * cam.px_per_m,
                (168, 172, 176),
            )
            for a, b in occlusions:  # the 0.30 m wide torso covers the centre exactly from a to b
                reach = 0.165  # walks in, slows down in front of the plate, walks out
                g = 0.75 / (cam.d * np.cos(cam.psi))  # where the line of sight to the plate crosses z = 0.75
                xc = x + (cam.cx_m + cam.d * np.sin(cam.psi) - x) * g
                if t[i] < a:
                    px = xc - reach - 1.5 * (a - t[i])
                elif t[i] > b:
                    px = xc + reach + 1.5 * (t[i] - b)
                else:
                    px = xc - reach + 2 * reach * (t[i] - a) / max(b - a, 1e-3)
                if abs(px - xc) < 2.6:
                    msk = np.zeros((h, w, 3), np.uint8)
                    _passer(img, cam, px, msk)
                    q = np.round(tr.stable_px[i]).astype(int)
                    if 0 <= q[0] < w and 0 <= q[1] < h:
                        tr.occluded[i] |= bool(msk[q[1], q[0], 0] > 90)
            if shake_px or pan_px or rot:
                img = cv2.warpAffine(
                    img, tr.camera[i], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101
                )
            if noise or brightness != 1.0:
                ox, oy = rng.integers(0, 64, 2)
                g_ = grain[oy : oy + h, ox : ox + w]
                img = np.clip(img * np.float32(brightness) + g_, 0, 255).astype(np.uint8)
            proc.stdin.write(img.tobytes())
    finally:
        proc.stdin.close()
        code = proc.wait()
    if code:
        raise RuntimeError(f"ffmpeg failed with exit code {code}")
    return tr
