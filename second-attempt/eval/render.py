"""Side-view barbell video with exact ground truth.

The bar follows the analytic motion of ``api/tests/analysis/simulate.py``. A planar figure with planted feet is solved
from the bar position, drawn with textured plates in a gym-like scene, then degraded the way a phone would: motion
blur over the exposure, hand shake, occlusion, sensor noise and H.264 or VP9 compression.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from second_attempt.contracts import Lift, Point2, Point3
from tests.analysis.simulate import Truth, simulate_set

SHIN, THIGH, TORSO, ANKLE_H, MID_FOOT = 0.41, 0.42, 0.45, 0.08, 0.06
SHIN_LEAN_RAD = np.radians(31)
SQUAT_ROM, TOP = 0.60, 1.34
PLATE_RADIUS_M = 0.225
SHIFT = 4                                   # OpenCV drawing with 1/16 px precision
ONE = 1 << SHIFT


@dataclass(frozen=True)
class Scene:
    name: str = "clean"
    seed: int = 1
    reps: int = 3
    fail_last: bool = False
    first_velocity: float = 0.45
    velocity_decay: float = 0.10
    drift_m: float = 0.015
    drift_growth_m: float = 0.0
    hips_rise: float = 0.0                  # how much faster the hips rise than the bar on a missed rep, 0..1
    width: int = 540
    height: int = 960
    fps: float = 30.0
    metres_per_pixel: float = 0.0025
    exposure_s: float = 1 / 120
    noise: float = 3.0                      # sensor noise, 8-bit levels
    shake_px: float = 0.6
    crf: int = 26
    dim: float = 1.0
    upright: bool = False                   # a rack post in front of the plate
    passer: bool = False                    # somebody walks through the shot
    spare_plates: bool = False              # same-size plates parked in the background
    yaw_deg: float = 0.0                    # camera not square to the plate
    plate_bgr: tuple[int, int, int] = (48, 42, 178)
    label: str | None = None


@dataclass
class ClipTruth:
    sim: Truth
    t: np.ndarray
    centre_px: np.ndarray                   # true plate centre in the image, camera shake included
    radius_px: float
    visible: np.ndarray                     # share of the plate face not covered, 0..1
    pose_px: list[list[Point2]]
    world: list[list[Point3]]


def _two_link(a: np.ndarray, b: np.ndarray, la: float, lb: float, side: float) -> np.ndarray:
    d = b - a
    dist = float(np.clip(np.linalg.norm(d), abs(la - lb) + 1e-3, la + lb - 1e-3))
    unit = d / np.linalg.norm(d)
    along = (la * la - lb * lb + dist * dist) / (2 * dist)
    off = np.sqrt(max(la * la - along * along, 0.0))
    return a + along * unit + side * off * np.array([-unit[1], unit[0]])


def _joints(bar: np.ndarray, hips_ahead: float) -> dict[str, np.ndarray]:
    """Planar joints in metres (x forward, y up). ``bar`` is relative to mid-foot."""
    ankle = np.array([-MID_FOOT, ANKLE_H])
    depth = float(np.clip((TOP - bar[1]) / SQUAT_ROM, 0, 1))
    lean = SHIN_LEAN_RAD * np.clip(depth - hips_ahead, 0, 1) ** 0.85
    knee = ankle + SHIN * np.array([np.sin(lean), np.cos(lean)])
    hip = _two_link(knee, bar, THIGH, TORSO, 1.0)
    trunk = (bar - hip) / np.linalg.norm(bar - hip)
    forward = np.array([trunk[1], -trunk[0]])
    shoulder = bar + 0.045 * trunk + 0.055 * forward
    neck = shoulder + 0.07 * trunk + 0.01 * forward
    head = neck + 0.14 * np.array([np.sin(0.4 * np.arctan2(trunk[0], trunk[1])),
                                   np.cos(0.4 * np.arctan2(trunk[0], trunk[1]))]) + np.array([0.025, 0.0])
    elbow = bar + np.array([-0.10, -0.23]) + 0.05 * trunk
    return dict(ankle=ankle, knee=knee, hip=hip, shoulder=shoulder, neck=neck, head=head, elbow=elbow, wrist=bar,
                heel=np.array([-MID_FOOT - 0.055, 0.03]), toe=np.array([0.15, 0.025]))


def _plate_face(bgr: tuple[int, int, int], size: int = 720) -> tuple[np.ndarray, np.ndarray]:
    face = np.zeros((size, size, 3), np.uint8)
    c, r = size // 2, size / 2 - 4

    def disc(share: float, colour, thickness: int = -1) -> None:
        cv2.circle(face, (c, c), round(r * share), tuple(int(v) for v in colour), thickness, cv2.LINE_AA)

    colour = np.array(bgr, float)
    disc(1.0, colour * 0.55)
    disc(0.965, colour)
    disc(0.80, colour * 0.72)
    disc(0.79, colour * 0.9)
    disc(0.45, colour * 0.5)
    disc(0.44, (150, 152, 155))
    disc(0.40, (118, 120, 124))
    disc(0.14, (70, 72, 74))
    for k in range(6):
        a = np.pi * k / 3
        cv2.circle(face, (round(c + 0.29 * r * np.cos(a)), round(c + 0.29 * r * np.sin(a))), round(0.03 * r),
                   (70, 72, 75), -1, cv2.LINE_AA)
    for text, angle in (("25 KG", 0), ("25 KG", 180)):
        layer = np.zeros((size, size), np.uint8)
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 2.3, 6)
        cv2.putText(layer, text, (c - w // 2, round(c - 0.56 * r) + h // 2), cv2.FONT_HERSHEY_DUPLEX, 2.3, 255, 6,
                    cv2.LINE_AA)
        layer = cv2.warpAffine(layer, cv2.getRotationMatrix2D((c, c), angle, 1), (size, size))[..., None] / 255
        face = (face * (1 - layer) + np.array([225, 228, 230]) * layer).astype(np.uint8)
    yy, xx = np.mgrid[:size, :size]
    light = 1.08 - 0.30 * (yy / size) - 0.08 * (xx / size)
    face = np.clip(face * light[..., None], 0, 255).astype(np.uint8)
    alpha = np.zeros((size, size), np.uint8)
    cv2.circle(alpha, (c, c), round(r), 255, -1, cv2.LINE_AA)
    return face, alpha


class Renderer:
    def __init__(self, scene: Scene) -> None:
        self.s = scene
        self.rng = np.random.default_rng(scene.seed)
        self.scale = 1 / scene.metres_per_pixel
        self.floor_y = scene.height * 0.80
        self.origin_x = scene.width * 0.50
        self.face, self.alpha = _plate_face(scene.plate_bgr)
        self.background = self._background()

    def px(self, p: np.ndarray, shake: np.ndarray) -> np.ndarray:
        return np.array([self.origin_x + p[0] * self.scale, self.floor_y - p[1] * self.scale]) + shake

    def _background(self) -> np.ndarray:
        s, rng = self.s, np.random.default_rng(self.s.seed + 1000)
        pad = 40                            # spare border so that camera shake never shows an edge
        h, w = s.height + 2 * pad, s.width + 2 * pad
        floor = int(self.floor_y) + pad - 60
        img = np.zeros((h, w, 3), np.float32)
        img[:floor] = np.linspace((96, 92, 88), (124, 120, 116), floor)[:, None]
        img[floor:] = np.linspace((52, 50, 50), (74, 72, 72), h - floor)[:, None]
        for x in range(-30, w, 150):
            cv2.rectangle(img, (x, 60), (x + 104, 250), (176, 170, 160), -1)
            cv2.rectangle(img, (x + 50, 60), (x + 54, 250), (92, 88, 84), -1)
        for row in range(3):                # dumbbell rack
            y = floor - 40 - 74 * row
            cv2.rectangle(img, (0, y), (w, y + 8), (48, 46, 46), -1)
            for x in range(8, w, 46):
                r = int(rng.integers(12, 17))
                tone = int(rng.integers(28, 60))
                cv2.circle(img, (x, y - r), r, (tone, tone, tone), -1, cv2.LINE_AA)
                cv2.circle(img, (x, y - r), r // 3, (110, 110, 112), -1, cv2.LINE_AA)
        if s.spare_plates:
            r = int(PLATE_RADIUS_M * self.scale * 0.92)
            for x, colour in ((70, (140, 84, 40)), (w - 70, (60, 150, 176))):
                face, alpha = _plate_face(colour)
                face, alpha = (cv2.resize(v, (2 * r, 2 * r), interpolation=cv2.INTER_AREA) for v in (face, alpha))
                x0, x1 = max(0, x - r), min(w, x + r)
                region = img[floor + 10 - 2 * r:floor + 10, x0:x1]
                cut = slice(x0 - x + r, x1 - x + r)
                a = alpha[:, cut, None] / 255
                region[:] = region * (1 - a) + face[:, cut] * a * 0.8
        img = cv2.GaussianBlur(img, (0, 0), 2.2)
        for x in range(-w, 2 * w, 90):      # floor tiles in perspective
            cv2.line(img, (w // 2 + (x - w // 2) // 3, floor), (x, h), (44, 43, 43), 1, cv2.LINE_AA)
        for x in (0.12, 0.93):              # the rack behind the lifter
            cx = int(w * x)
            cv2.rectangle(img, (cx - 9, 110), (cx + 9, floor + 50), (40, 40, 44), -1)
            for y in range(140, floor, 26):
                cv2.circle(img, (cx, y), 3, (96, 96, 98), -1, cv2.LINE_AA)
        texture = cv2.resize(rng.normal(0, 1, (h // 3, w // 3)).astype(np.float32), (w, h))
        img += texture[..., None] * 3.0
        mat = np.array([[pad + 30, floor + 62], [w - pad - 30, floor + 62], [w, floor + 150], [0, floor + 150]])
        cv2.fillPoly(img, [mat], (38, 36, 36), cv2.LINE_AA)
        return np.clip(img, 0, 255).astype(np.uint8)

    def _limb(self, img, a, b, ra: float, rb: float, colour) -> None:
        d = b - a
        length = np.linalg.norm(d) + 1e-9
        n = np.array([-d[1], d[0]]) / length
        ra, rb = ra * self.scale, rb * self.scale
        for grow, tone in ((1.0, 0.78), (0.72, 1.0), (0.32, 1.12)):
            shade = tuple(float(min(255, c * tone)) for c in colour)
            off = n * 0.18 * (1 - grow) * ra
            quad = np.array([a + n * ra * grow, b + n * rb * grow, b - n * rb * grow, a - n * ra * grow]) + off
            cv2.fillPoly(img, [np.round(quad * ONE).astype(np.int32)], shade, cv2.LINE_AA, SHIFT)
            for p, r in ((a, ra), (b, rb)):
                centre = np.round((p + off) * ONE).astype(int)
                cv2.circle(img, tuple(int(v) for v in centre), int(r * grow * ONE), shade, -1, cv2.LINE_AA, SHIFT)

    def _plate(self, img, centre: np.ndarray, radius: float, angle: float, tone: float) -> None:
        size = self.face.shape[0]
        k = radius / (size / 2 - 4)
        squeeze = np.cos(np.radians(self.s.yaw_deg))
        rot = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        m = np.diag([squeeze, 1.0]) @ rot * k
        x0, y0 = np.floor(centre - radius - 3).astype(int)
        side = int(2 * radius + 8)
        # Box filter by rendering at 3x and shrinking: the plate texture is larger than its image.
        up = 3
        local = (centre - [x0, y0]) * up + (up - 1) / 2
        m = m * up
        offset = local - m @ np.array([size / 2, size / 2])
        warp = np.column_stack([m, offset])
        face = cv2.warpAffine(self.face, warp, (side * up, side * up), flags=cv2.INTER_LINEAR)
        alpha = cv2.warpAffine(self.alpha, warp, (side * up, side * up), flags=cv2.INTER_LINEAR)
        face = cv2.resize(face, (side, side), interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, (side, side), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
        xa, xb, ya, yb = max(0, x0), min(w, x0 + side), max(0, y0), min(h, y0 + side)
        if xa >= xb or ya >= yb:
            return
        cut = (slice(ya - y0, yb - y0), slice(xa - x0, xb - x0))
        a = alpha[cut][..., None] / 255
        img[ya:yb, xa:xb] = img[ya:yb, xa:xb] * (1 - a) + face[cut] * a * tone

    def _draw(self, bar: np.ndarray, hips_ahead: float, shake: np.ndarray, t: float) -> np.ndarray:
        s = self.s
        shift = np.array([[1, 0, shake[0] - 40], [0, 1, shake[1] - 40]], np.float32)
        img = cv2.warpAffine(self.background, shift, (s.width, s.height)).astype(np.float32)
        j = {k: self.px(v, shake) for k, v in _joints(bar, hips_ahead).items()}
        far = np.array([0.035, 0.028]) * [self.scale, -self.scale]
        skin, shirt, shorts, shoe = (112, 138, 186), (92, 74, 58), (52, 46, 44), (206, 204, 200)
        shadow = img.copy()
        centre = tuple(int(v) for v in self.px(np.array([0.02, -0.005]), shake))
        cv2.ellipse(shadow, centre, (int(0.34 * self.scale), int(0.05 * self.scale)), 0, 0, 360, (16, 16, 16), -1)
        img = cv2.addWeighted(img, 0.55, shadow, 0.45, 0)

        def leg(offset, tone):
            hip, knee, ankle, heel, toe = (j[k] + offset for k in ("hip", "knee", "ankle", "heel", "toe"))
            self._limb(img, heel, toe, 0.036, 0.026, tuple(c * tone for c in shoe))
            self._limb(img, knee, ankle, 0.056, 0.036, tuple(c * tone for c in skin))
            self._limb(img, hip, knee, 0.092, 0.060, tuple(c * tone for c in shorts))

        self._plate(img, j["wrist"] + far * 0.7, PLATE_RADIUS_M * self.scale * 0.96, 0.4, 0.45)
        leg(far, 0.55)
        self._limb(img, j["hip"], j["shoulder"], 0.105, 0.115, shirt)
        self._limb(img, j["shoulder"], j["neck"], 0.05, 0.047, skin)
        head = np.round(j["head"] * ONE).astype(int)
        axes = tuple(int(v * self.scale * ONE) for v in (0.082, 0.112))
        cv2.ellipse(img, tuple(int(v) for v in head), axes, 8, 0, 360, tuple(float(c) for c in skin), -1,
                    cv2.LINE_AA, SHIFT)
        cv2.ellipse(img, tuple(int(v) for v in head + [int(-6 * ONE), int(-10 * ONE)]),
                    tuple(int(a * 0.92) for a in axes), 8, 150, 330, (34.0, 38.0, 46.0), -1, cv2.LINE_AA, SHIFT)
        leg(np.zeros(2), 1.0)
        self._limb(img, j["shoulder"], j["elbow"], 0.050, 0.042, shirt)
        self._limb(img, j["elbow"], j["wrist"], 0.040, 0.030, skin)
        self._plate(img, j["wrist"], PLATE_RADIUS_M * self.scale, 0.12 * np.sin(1.3 * t), 1.0)
        for r, colour in ((0.030, (168, 170, 172)), (0.020, (212, 214, 216))):
            c = np.round(j["wrist"] * ONE).astype(int)
            cv2.circle(img, tuple(int(v) for v in c), int(r * self.scale * ONE), colour, -1, cv2.LINE_AA, SHIFT)
        for x0, x1, tone in self._occluders(t):
            a, b = int(round(x0 + shake[0])), int(round(x1 + shake[0]))
            if b > 0 and a < s.width:
                img[:, max(0, a):b] = (tone, tone, tone + 4)
                img[:, max(0, a):max(0, a) + 3] = tone * 1.7
        return img

    def _occluders(self, t: float) -> list[tuple[float, float, float]]:
        s, out = self.s, []
        if s.upright:
            x = self.origin_x + 0.10 * self.scale
            out.append((x, x + 0.06 * self.scale, 44.0))
        if s.passer:                        # 0.45 m wide, walking at 1.1 m/s, in front of the plate at t = 4 s
            x = self.origin_x + (t - 4.0) * 1.1 * self.scale
            out.append((x - 0.225 * self.scale, x + 0.225 * self.scale, 62.0))
        return out

    def visible(self, centre: np.ndarray, shake: np.ndarray, t: float) -> float:
        r = PLATE_RADIUS_M * self.scale
        u = np.linspace(-1, 1, 401)
        chord = np.sqrt(1 - u * u)
        x = centre[0] + u * r
        open_ = np.ones_like(u, bool)
        for a, b, _ in self._occluders(t):
            open_ &= ~((x >= a + shake[0]) & (x <= b + shake[0]))
        return float((chord * open_).sum() / chord.sum())

    def finish(self, img: np.ndarray, t: float) -> np.ndarray:
        s = self.s
        img = img * s.dim
        grain = self.rng.normal(0, 1, img.shape[:2])[..., None] * s.noise
        chroma = self.rng.normal(0, 0.5, img.shape) * s.noise
        img = np.clip(img + (grain + chroma) * np.sqrt(0.4 + img / 255), 0, 255).astype(np.uint8)
        if s.label:
            size, _ = cv2.getTextSize(s.label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
            cv2.rectangle(img, (14, 14), (30 + size[0], 44), (18, 18, 18), -1)
            cv2.putText(img, s.label, (22, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 240, 240), 1, cv2.LINE_AA)
        return img


def _shake(scene: Scene, n: int, rng: np.random.Generator) -> np.ndarray:
    raw = rng.normal(0, 1, (n, 2))
    kernel = np.hanning(max(5, int(scene.fps * 0.5)))
    smooth = np.column_stack([np.convolve(raw[:, k], kernel, mode="same") for k in range(2)])
    return scene.shake_px * smooth / (smooth.std(0) + 1e-9)


def _blaze_pose(renderer: Renderer, joints: dict[str, np.ndarray], shake: np.ndarray):
    hip = joints["hip"]
    head = joints["head"]
    pose, world = [], []
    spots = {0: head + [0.09, -0.01], 7: head, 9: head + [0.07, -0.05]}
    for k in range(1, 7):
        spots[k] = head + [0.065, 0.025]
    spots[8], spots[10] = spots[7], spots[9]
    for left, name in ((11, "shoulder"), (13, "elbow"), (15, "wrist"), (17, "wrist"), (19, "wrist"), (21, "wrist"),
                       (23, "hip"), (25, "knee"), (27, "ankle"), (29, "heel"), (31, "toe")):
        spots[left] = spots[left + 1] = joints[name]
    for k in range(33):
        p = spots[k]
        half = 0.0 if k == 0 else 0.07 if k < 11 else 0.19 if k < 15 else 0.24 if k < 23 else 0.12
        # Facing right, the near side is the lifter's right side. BlazePose z grows away from the camera.
        z = -half if k % 2 == 0 else half
        q = renderer.px(p, shake)
        pose.append(Point2(x=float(q[0]), y=float(q[1]), score=1.0))
        world.append(Point3(x=float(p[0] - hip[0]), y=float(hip[1] - p[1]), z=float(z), score=1.0))
    return pose, world


def render(scene: Scene, outputs: list[Path]) -> ClipTruth:
    """Write the clip to every path in ``outputs`` (.mp4 or .webm) and return what is true about it."""
    _, sim = simulate_set(Lift.squat, scene.reps, scene.fail_last, noise_px=0.0, seed=scene.seed, fps=scene.fps,
                          first_velocity=scene.first_velocity, velocity_decay=scene.velocity_decay,
                          drift_m=scene.drift_m, drift_growth_m=scene.drift_growth_m,
                          metres_per_pixel=scene.metres_per_pixel, pose=False)
    renderer = Renderer(scene)
    n = int(sim.t[-1] * scene.fps)
    times = np.arange(n) / scene.fps
    shakes = _shake(scene, n, np.random.default_rng(scene.seed + 7))
    ahead = np.zeros_like(sim.t)
    if scene.fail_last and scene.hips_rise:
        a, b = sim.reps[-1].concentric
        up = np.clip((sim.t - a) / (b - a), 0, 1)
        down = np.clip((sim.t - b - 0.4) / 0.6, 0, 1)
        ahead = scene.hips_rise * 0.5 * (np.sin(np.pi * up / 2) ** 2) * (1 - down)
    writers = [_writer(scene, path) for path in outputs]
    truth = ClipTruth(sim, times, np.zeros((n, 2)), PLATE_RADIUS_M / scene.metres_per_pixel, np.zeros(n), [], [])

    def bar_at(t):
        return np.array([np.interp(t, sim.t, sim.x_m), np.interp(t, sim.t, sim.y_m)])

    for k, t in enumerate(times):
        moved = np.linalg.norm(bar_at(t + scene.exposure_s / 2) - bar_at(t - scene.exposure_s / 2)) * renderer.scale
        steps = int(np.clip(np.ceil(moved * 2), 1, 9))
        offsets = (np.arange(steps) + 0.5) / steps - 0.5
        hips = float(np.interp(t, sim.t, ahead))
        img = sum(renderer._draw(bar_at(t + o * scene.exposure_s), hips, shakes[k], t + o * scene.exposure_s)
                  for o in offsets) / steps
        frame = renderer.finish(img, t)
        for writer in writers:
            writer.stdin.write(frame.tobytes())
        truth.centre_px[k] = renderer.px(bar_at(t), shakes[k])
        truth.visible[k] = renderer.visible(truth.centre_px[k], shakes[k], t)
        pose, world = _blaze_pose(renderer, _joints(bar_at(t), hips), shakes[k])
        truth.pose_px.append(pose)
        truth.world.append(world)
    for writer, path in zip(writers, outputs, strict=True):
        writer.stdin.close()
        if writer.wait():
            raise RuntimeError(f"ffmpeg could not write {path}")
    return truth


def _writer(scene: Scene, path: Path) -> subprocess.Popen:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".webm":
        codec = ["-c:v", "libvpx-vp9", "-crf", str(scene.crf + 8), "-b:v", "0", "-row-mt", "1", "-cpu-used", "3"]
    else:
        codec = ["-c:v", "libx264", "-crf", str(scene.crf), "-preset", "medium", "-movflags", "+faststart"]
    # A one second keyframe interval keeps scrubbing smooth in the browser.
    return subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s",
         f"{scene.width}x{scene.height}", "-r", str(scene.fps), "-i", "-", *codec, "-g", str(round(scene.fps)),
         "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)
