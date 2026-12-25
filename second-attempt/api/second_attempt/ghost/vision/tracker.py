"""Single-target plate track: detector anchors, optical flow, template and rim checks, Kalman gating."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

from second_attempt.ghost.contracts import TrackState

from .decode import FrameStore
from .detectors import ClassicalPlateDetector, PlateDetection, PlateDetector
from .ellipse import Ellipse, fit_rim

TPL = 64  # template side, covers +-0.8 radius
PAD = 5
COAST_S = 1.2  # longest gap filled with predictions


# ---------- choosing the working plate ----------
@dataclass
class Path:
    dets: dict[int, PlateDetection]  # frame -> detection
    score: float
    travel: float  # vertical travel, in radii


def choose_path(
    times: list[float], frames: list[int], dets: list[list[PlateDetection]], pretrained: bool
) -> tuple[Path | None, list[Path]]:
    """Link sampled detections into paths (dynamic programming), rank them, return (best, all).

    A stored plate can look perfect in every frame, but it does not move; the working plate does.
    """
    left = [list(d) for d in dets]
    paths: list[Path] = []
    for _ in range(2 if pretrained else 7):
        p = _best_chain(times, frames, left)
        if p is None:
            break
        paths.append(p)
        for k, f in enumerate(frames):
            if f in p.dets:
                left[k].remove(p.dets[f])
    if not paths:
        return None, []
    n = len(frames)

    def rank(p: Path) -> float:
        presence = len(p.dets) / n
        size = float(np.median([d.r for d in p.dets.values()]))
        if pretrained:
            return p.score / n * (0.7 + 0.3 * min(1.0, p.travel / 1.0))
        return (p.score / n) * (0.25 + 0.75 * min(1.0, p.travel / 1.2)) * (0.5 + 0.5 * presence) * size**0.35

    paths.sort(key=rank, reverse=True)
    top = rank(paths[0])
    for p in paths:
        p.score = rank(p) / top if top > 0 else 0.0
    return paths[0], paths


def _best_chain(times: list[float], frames: list[int], dets: list[list[PlateDetection]]) -> Path | None:
    nodes = [(k, d) for k, ds in enumerate(dets) for d in ds]
    if not nodes:
        return None
    best = [d.score for _, d in nodes]
    prev = [-1] * len(nodes)
    for a, (ka, da) in enumerate(nodes):
        for b in range(a):
            kb, db = nodes[b]
            if kb >= ka or ka - kb > 6:
                continue
            dt = max(times[ka] - times[kb], 1e-3)
            r = (da.r + db.r) / 2
            grow = abs(math.log(da.r / db.r))
            dist = math.hypot(da.cx - db.cx, da.cy - db.cy) / r
            if grow > 0.35 or dist > 10 * dt + 0.5 or abs(da.cx - db.cx) / r > 6 * dt + 0.5:
                continue  # 10 radii/s is about 2.2 m/s
            gain = best[b] + da.score - 1.5 * grow - 0.02 * dist - 0.05 * (ka - kb - 1)
            if gain > best[a]:
                best[a], prev[a] = gain, b
    a = int(np.argmax(best))
    total = best[a]
    chain: dict[int, PlateDetection] = {}
    while a >= 0:
        k, d = nodes[a]
        chain[frames[k]] = d
        a = prev[a]
    chain = dict(sorted(chain.items()))
    y = np.array([d.cy for d in chain.values()])
    r = float(np.median([d.r for d in chain.values()]))
    travel = float((np.percentile(y, 95) - np.percentile(y, 5)) / r) if len(y) > 2 else 0.0
    return Path(chain, float(total), travel)


# ---------- filter ----------
class Kalman:
    """Constant-acceleration filter, both axes share one covariance."""

    def __init__(self, x: float, y: float, sigma: float, r: float):
        self.x = np.array([[x, y], [0, 0], [0, 0]], float)
        self.p = np.diag([sigma**2, (4 * r) ** 2, (15 * r) ** 2]).astype(float)
        self.q = (120.0 * r) ** 2  # jerk spectral density, px^2/s^5

    def predict(self, dt: float, coast: bool = False) -> None:
        f = np.array([[1, dt, dt * dt / 2], [0, 1, dt], [0, 0, 1]])
        if coast:  # bars stop; do not extrapolate acceleration for long
            f[2, 2] = math.exp(-dt / 0.08)
            f[1, 1] = math.exp(-dt / 0.6)
        g = np.array([dt**3 / 6, dt * dt / 2, dt])
        self.x = f @ self.x
        self.p = f @ self.p @ f.T + np.outer(g, g) * self.q / max(dt, 1e-3)

    def gate(self, x: float, y: float, sigma: float) -> float:
        """Mahalanobis distance of a position measurement."""
        return math.hypot(x - self.x[0, 0], y - self.x[0, 1]) / math.sqrt(self.p[0, 0] + sigma**2)

    def update(self, x: float, y: float, sigma: float) -> None:
        s = self.p[0, 0] + sigma**2
        k = self.p[:, 0] / s
        self.x += np.outer(k, [x - self.x[0, 0], y - self.x[0, 1]])
        self.p -= np.outer(k, self.p[0])

    @property
    def pos(self) -> tuple[float, float]:
        return float(self.x[0, 0]), float(self.x[0, 1])


# ---------- flow ----------
@dataclass
class Flow:
    x: float
    y: float
    angle: float  # rotation this step, rad
    n: int
    ratio: float
    rms: float


def flow_step(
    prev: np.ndarray, cur: np.ndarray, e: Ellipse, guess: tuple[float, float], max_step: float
) -> Flow | None:
    """Carry the plate centre from prev to cur by the consensus similarity of points on the plate."""
    pad = int(e.r * 1.6 + max_step)
    x0, y0 = int(max(0, e.cx - pad)), int(max(0, e.cy - pad))
    x1, y1 = int(min(prev.shape[1], e.cx + pad)), int(min(prev.shape[0], e.cy + pad))
    if x1 - x0 < 24 or y1 - y0 < 24:
        return None
    a, b = prev[y0:y1, x0:x1], cur[y0:y1, x0:x1]
    mask = np.zeros(a.shape, np.uint8)
    cv2.ellipse(
        mask,
        (round(e.cx - x0), round(e.cy - y0)),
        (round(e.rx * 1.02), round(e.ry * 1.02)),
        0,
        0,
        360,
        255,
        -1,
    )
    pts = cv2.goodFeaturesToTrack(a, 90, 0.008, max(3.0, e.r * 0.07), mask=mask, blockSize=5)
    if pts is None or len(pts) < 6:
        return None
    win = int(np.clip(e.r * 0.3, 11, 25)) | 1
    lk = {"winSize": (win, win), "maxLevel": 3, "criteria": (3, 20, 0.01)}
    shift = np.array([guess[0] - e.cx, guess[1] - e.cy], np.float32)
    nxt, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, pts + shift, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
    back, ok2, _ = cv2.calcOpticalFlowPyrLK(b, a, nxt, pts.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
    p, q = pts[:, 0], nxt[:, 0]
    good = (ok[:, 0] == 1) & (ok2[:, 0] == 1) & (np.hypot(*(back[:, 0] - p).T) < 0.6)
    if good.sum() < 6:
        return None
    p, q = p[good], q[good]
    c = np.array([e.cx - x0, e.cy - y0])
    tol = max(0.6, 0.008 * e.r)
    best: Flow | None = None
    pool = np.ones(len(p), bool)
    for _ in range(2):  # second model: a static rack post can out-vote the plate
        if pool.sum() < 6:
            break
        m, inl = cv2.estimateAffinePartial2D(
            p[pool], q[pool], method=cv2.RANSAC, ransacReprojThreshold=tol, maxIters=300, confidence=0.99
        )
        if m is None:
            break
        inl = inl[:, 0].astype(bool)
        s = math.hypot(m[0, 0], m[1, 0])
        d = m @ np.array([c[0], c[1], 1])
        n = int(inl.sum())
        if 0.93 < s < 1.07 and n >= 5:
            res = p[pool][inl] @ m[:, :2].T + m[:, 2] - q[pool][inl]
            f = Flow(
                float(d[0] + x0),
                float(d[1] + y0),
                math.atan2(m[1, 0], m[0, 0]),
                n,
                n / len(p),
                float(np.sqrt(np.mean(res**2))),
            )
            near = math.hypot(f.x - guess[0], f.y - guess[1])
            if best is None or (
                near < 0.5 * math.hypot(best.x - guess[0], best.y - guess[1])
                and f.n > 0.35 * best.n
                and near < 0.15 * e.r
            ):
                best = f
        idx = np.nonzero(pool)[0]
        pool[idx[inl]] = False
    return best


# ---------- template ----------
def _patch(gray: np.ndarray, e: Ellipse, angle: float, pad: int = 0) -> np.ndarray:
    """Plate interior, rotated back by ``angle``: a rotating plate keeps a constant appearance."""
    n = TPL + 2 * pad
    k = 1.6 / TPL
    ca, sa = math.cos(angle), math.sin(angle)
    m = np.array([[e.rx * k * ca, -e.rx * k * sa, 0], [e.ry * k * sa, e.ry * k * ca, 0]], np.float64)
    m[:, 2] = np.array([e.cx, e.cy]) - m[:, :2] @ np.array([(n - 1) / 2, (n - 1) / 2])
    return cv2.warpAffine(
        gray, m, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE
    )


_yy, _xx = np.mgrid[:TPL, :TPL] - (TPL - 1) / 2
_DISC = _xx**2 + _yy**2 <= (TPL / 2) ** 2


def template_match(gray: np.ndarray, tpl: np.ndarray, e: Ellipse, angle: float) -> tuple[float, float, float]:
    """(NCC peak, dx, dy): sub-pixel offset of the plate relative to ``e``, in analysis px."""
    big = _patch(gray, e, angle, PAD)
    res = cv2.matchTemplate(big, tpl, cv2.TM_CCOEFF_NORMED)
    _, peak, _, (u, v) = cv2.minMaxLoc(res)

    def sub(line: np.ndarray, k: int) -> float:
        if not 0 < k < len(line) - 1:
            return 0.0
        den = line[k - 1] - 2 * line[k] + line[k + 1]
        return float(0.5 * (line[k - 1] - line[k + 1]) / den) if abs(den) > 1e-9 else 0.0

    ox, oy = u + sub(res[v], u) - PAD, v + sub(res[:, u], v) - PAD
    k = 1.6 / TPL
    ca, sa = math.cos(angle), math.sin(angle)
    return float(peak), e.rx * k * (ca * ox - sa * oy), e.ry * k * (sa * ox + ca * oy)


# ---------- track ----------
@dataclass
class Anchor:
    i: int
    e: Ellipse
    manual: bool = False


@dataclass
class Obs:
    """What was measured in one frame. No measurements means the frame was not observed."""

    state: TrackState = TrackState.lost
    absolute: list[tuple[float, float, float, str]] = field(default_factory=list)  # x, y, sigma, source
    score: float = 0.0
    e: Ellipse | None = None
    box: PlateDetection | None = None
    rim: Ellipse | None = None
    jump: bool = False


class PlateTracker:
    def __init__(
        self,
        store: FrameStore,
        detector: PlateDetector,
        hidden: set[int],
        cached: dict[int, list[PlateDetection]],
        tick: Callable[[], None] = lambda: None,
        guide: dict[int, PlateDetection] | None = None,
        decoys: list[PlateDetection] | None = None,
    ):
        """guide: detections of the globally chosen path. decoys: other plates that never move."""
        self.guide, self.decoys = guide or {}, decoys or []
        self.store, self.det, self.hidden, self.cached, self.tick = store, detector, hidden, cached, tick
        self.t = np.array(store.t)
        fps = (len(self.t) - 1) / max(self.t[-1] - self.t[0], 1e-6) if len(self.t) > 1 else 30.0
        self.stride = max(5, round(0.2 * fps)) if detector.pretrained else max(6, round(0.25 * fps))
        self.retry = max(2, round(0.07 * fps))
        self.det_calls = 0

    # -- detector access
    def _detect(self, i: int, e: Ellipse, reach: float) -> list[PlateDetection]:
        """Detections near ``e``. reach: search half-width beyond the plate, in radii."""
        if i in self.cached and reach > 3:
            return self.cached[i]
        self.det_calls += 1
        img = self.store.bgr(i)
        if self.det.pretrained:
            if reach > 3:
                self.cached[i] = self.det.detect(img)
                return self.cached[i]
            # the crop model was trained on squares of 2.5 plate diameters
            half = min(e.r * max(2.5, 1 + reach), 0.5 * min(self.store.w, self.store.h))
            cx = float(np.clip(e.cx, half, max(half, self.store.w - half)))
            cy = float(np.clip(e.cy, half, max(half, self.store.h - half)))
            return self.det.detect(img, (cx - half, cy - half, cx + half, cy + half))
        half = e.r * (1.5 + reach)
        roi = (e.cx - half, e.cy - half, e.cx + half, e.cy + half)
        if isinstance(self.det, ClassicalPlateDetector):
            return self.det.detect(img, roi, radius=e.r)
        return self.det.detect(img, roi)

    def _pick(self, dets: list[PlateDetection], e: Ellipse, limit: float) -> PlateDetection | None:
        best, best_v = None, 0.0
        for d in dets:
            d = self._uncut(d, e)
            dist = math.hypot(d.cx - e.cx, d.cy - e.cy)
            if dist > limit or not 0.75 < d.r / e.r < 1.33:
                continue
            if dist > 0.4 * e.r and any(
                math.hypot(d.cx - q.cx, d.cy - q.cy) < 0.3 * q.r for q in self.decoys
            ):
                continue
            v = d.score * math.exp(-0.5 * (dist / (0.6 * limit)) ** 2)
            if v > best_v:
                best, best_v = d, v
        return best if best is not None and best.score >= (0.3 if self.det.pretrained else 0.45) else None

    def _uncut(self, d: PlateDetection, e: Ellipse) -> PlateDetection:
        """A box cut by the picture border has a wrong centre: rebuild it from the free side and size."""
        w, h = self.store.w, self.store.h
        x0, x1, y0, y1 = d.cx - d.rx, d.cx + d.rx, d.cy - d.ry, d.cy + d.ry
        cx, cy, rx, ry = d.cx, d.cy, d.rx, d.ry
        if (x0 < 2) != (x1 > w - 3) and 0.3 * e.rx < d.rx < e.rx:
            cx, rx = (x1 - e.rx if x0 < 2 else x0 + e.rx), e.rx
        if (y0 < 2) != (y1 > h - 3) and 0.3 * e.ry < d.ry < e.ry:
            cy, ry = (y1 - e.ry if y0 < 2 else y0 + e.ry), e.ry
        return d if (cx, cy) == (d.cx, d.cy) else replace(d, cx=cx, cy=cy, rx=rx, ry=ry, score=0.7 * d.score)

    # -- one direction
    def run(self, start: Anchor, stop: int) -> tuple[dict[int, Obs], dict[int, tuple[float, float, float]]]:
        """Track from an anchor towards frame ``stop`` (exclusive of any other anchor)."""
        step = 1 if stop >= start.i else -1
        e, i0 = start.e, start.i
        out: dict[int, Obs] = {}
        rel: dict[int, tuple[float, float, float]] = {}
        if start.manual:
            first = Obs(TrackState.manual, [(e.cx, e.cy, 1.0 / self.store.scale, "manual")], 1.0, e)
        else:
            first = Obs(TrackState.detected, [(e.cx, e.cy, 1.0, "seed")], 0.9, e)
            seed = self._pick(self.cached.get(i0, []), e, 0.3 * e.r)
            if seed:
                first.box, first.score = seed, seed.score
        out[i0] = first
        kf = Kalman(e.cx, e.cy, 1.0, e.r)
        gray = self.store.gray(i0)
        anchor_tpl = recent_tpl = _patch(gray, e, 0.0)
        angle, recent_angle = 0.0, 0.0
        since_det, denied, starved, gap = 0, 0, 0, 0.0  # gap: seconds without an observation
        prev, prev_seen = gray, True
        for i in range(i0 + step, stop + step, step):
            self.tick()
            dt = abs(self.t[i] - self.t[i - step])
            gray = self.store.gray(i)
            kf.predict(dt, coast=not prev_seen)
            px, py = kf.pos
            if i in self.hidden:
                out[i] = Obs(TrackState.lost)
                gap, prev, prev_seen = gap + dt, gray, False
                continue
            obs = Obs(TrackState.predicted)
            if prev_seen:
                f = flow_step(prev, gray, e, (px, py), max(8.0, 12 * e.r * dt))
                cand, evidence, rim, ncc, cover = None, 0.0, None, 0.0, 0.0
                if f is not None and kf.gate(f.x, f.y, 0.1 * e.r) < 6:
                    cand = e.moved(f.x, f.y)
                    ang = angle + f.angle
                    n1, dx1, dy1 = template_match(gray, recent_tpl, cand, ang - recent_angle)
                    n0, dx0, dy0 = template_match(gray, anchor_tpl, cand, ang)
                    ncc = max(n0, n1)
                    rim = fit_rim(gray, cand, 0.07)
                    cover = rim.coverage if rim and _agrees(rim.ellipse, cand, 0.08) else 0.0
                    evidence = 0.55 * max(ncc, 0) + 0.45 * min(1.0, cover / 0.7)
                    # hold on to the texture between detections, without letting highlights drag the centre
                    dx, dy = (dx0, dy0) if n0 > n1 else (dx1, dy1)
                    if ncc > 0.85 and math.hypot(dx, dy) < 0.03 * e.r + 0.5:
                        cand = cand.moved(cand.cx + 0.5 * dx, cand.cy + 0.5 * dy)
                starved = 0 if cover >= 0.4 else starved + 1
                doubt = cand is None or evidence < 0.55 or f.ratio < 0.35
                hit = None
                since_det += 1
                calm = evidence > 0.8 and rim is not None and rim.coverage > 0.6 and self.det.pretrained
                if (
                    since_det >= self.stride * (1.6 if calm and not denied else 1)
                    or i in self.cached
                    or (doubt and since_det >= 2)
                ):
                    base = cand or e.moved(px, py)
                    wide = cand is None or starved >= self.stride or (denied and evidence < 0.85)
                    hit = self._pick(
                        self._detect(i, base, 1.2 if wide else 0.6), base, (1.0 if wide else 0.35) * e.r
                    )
                    since_det = 0
                    denied = 0 if hit else denied + 1
                mark = self.guide.get(i)
                if hit is None and mark is not None and cand is not None:
                    mark = self._uncut(mark, e)
                    if math.hypot(mark.cx - cand.cx, mark.cy - cand.cy) > 0.5 * e.r:
                        hit = mark  # flow may have slid off; the whole-clip path says where the bar is
                switched = False
                if hit is not None and cand is not None:
                    if math.hypot(hit.cx - cand.cx, hit.cy - cand.cy) > 0.12 * e.r:
                        # Two hypotheses. Detector boxes can be half a plate off on unusual plates, and flow
                        # can slide: the one with a visible rim around it wins, ties go to continuity.
                        there = fit_rim(gray, e.moved(hit.cx, hit.cy), 0.12)
                        cover_hit = there.coverage if there and _agrees(there.ellipse, e, 0.15, hit) else 0.0
                        if cover_hit > cover + 0.1 or (evidence < 0.5 and cover_hit >= cover):
                            cand, rim, switched, denied = None, None, True, 0
                            self._retract(out, rel, i, step)
                        else:
                            hit = None
                if hit is None and cand is not None:
                    lost_look = evidence < (0.42 if self.det.pretrained else 0.5)
                    if lost_look or (denied >= 2 and evidence < 0.62):
                        cand = None
                if hit is not None or cand is not None:
                    c = cand or e.moved(hit.cx, hit.cy)
                    if hit is not None:
                        rim = rim or fit_rim(gray, e.moved(hit.cx, hit.cy), 0.1)
                    obs.state = TrackState.detected if hit else TrackState.tracked
                    obs.score = float(np.clip(max(evidence, hit.score) if hit else evidence, 0, 1))
                    if hit is None and denied >= 2 and evidence < 0.85:
                        obs.score *= 0.7  # the detector keeps saying the plate is not here
                    if hit is not None:
                        obs.box = hit
                        obs.jump = switched
                        sigma = max(0.8, 0.02 * e.r)
                        obs.absolute.append((hit.cx, hit.cy, sigma, "box"))
                        c = c.moved(c.cx + 0.3 * (hit.cx - c.cx), c.cy + 0.3 * (hit.cy - c.cy))
                    if rim and rim.coverage >= 0.5 and rim.arc >= 0.8 and _agrees(rim.ellipse, c, 0.08):
                        obs.rim = rim.ellipse
                        q = rim.ellipse
                        obs.absolute.append((q.cx, q.cy, max(0.5, 0.01 * e.r) / rim.coverage, "rim"))
                        c = Ellipse(
                            c.cx + 0.3 * (q.cx - c.cx),
                            c.cy + 0.3 * (q.cy - c.cy),
                            c.rx + 0.05 * (q.rx - c.rx),
                            c.ry + 0.05 * (q.ry - c.ry),
                            c.skew + 0.05 * (q.skew - c.skew),
                        )
                    if cand is not None and f is not None:
                        sf = math.hypot(0.12 + f.rms / math.sqrt(max(f.n - 2, 1)), 0.002 * e.r)
                        d = (f.x - e.cx, f.y - e.cy)
                        rel[i if step < 0 else i - 1] = (-d[0], -d[1], sf) if step < 0 else (*d, sf)
                        angle += f.angle
                    e = c
                    kf.update(e.cx, e.cy, 0.6 if cand is not None else 0.03 * e.r)
                    gap, prev_seen = 0.0, True
                    if hit is not None and evidence > 0.6 or evidence > 0.85 and since_det % 5 == 0:
                        recent_tpl, recent_angle = _patch(gray, e, angle), angle
                else:
                    prev_seen, since_det, gap = False, 0, dt
            else:
                gap += dt
                since_det += 1
                # expanding gate around the coasting prediction
                if since_det >= self.retry or i in self.cached or i in self.guide:
                    since_det = 0
                    guess = e.moved(px, py)
                    reach = min(1.0 + 4 * gap, 3.0) if gap < 0.8 else 9.0
                    limit = e.r * min(0.6 + 5 * gap, 6.0)
                    mark = self.guide.get(i)
                    hit = (
                        self._uncut(mark, e)
                        if mark is not None
                        else self._pick(self._detect(i, guess, reach), guess, limit)
                    )
                    if hit is not None and not self.det.pretrained:
                        hit = self._confirm(gray, hit, e, anchor_tpl)
                    if hit is not None:
                        obs.state, obs.score, obs.box = TrackState.detected, hit.score, hit
                        obs.absolute.append((hit.cx, hit.cy, max(0.8, 0.02 * e.r), "box"))
                        e = e.moved(hit.cx, hit.cy)
                        rim = fit_rim(gray, e, 0.1)
                        if rim and rim.coverage >= 0.5 and rim.arc >= 0.8 and _agrees(rim.ellipse, e, 0.1):
                            obs.rim = rim.ellipse
                            q = rim.ellipse
                            obs.absolute.append((q.cx, q.cy, max(0.5, 0.012 * e.r), "rim"))
                        kf = Kalman(e.cx, e.cy, 0.03 * e.r, e.r)
                        recent_tpl, recent_angle = _patch(gray, e, angle), angle
                        prev_seen, denied, gap = True, 0, 0.0
            if obs.state is TrackState.predicted:
                obs.score = 0.25 * math.exp(-gap / 0.4)
            else:
                obs.e = e
            out[i] = obs
            prev = gray
        return out, rel

    @staticmethod
    def _retract(out: dict[int, Obs], rel: dict[int, tuple[float, float, float]], i: int, step: int) -> None:
        """The track had slid off by frame i: withdraw what was claimed since the last solid frame."""
        j = i - step
        while j in out and out[j].state is TrackState.tracked and out[j].score < 0.85:
            out[j] = Obs(TrackState.predicted, score=0.1)
            rel.pop(j, None)
            rel.pop(j - 1, None)
            j -= step

    @staticmethod
    def _confirm(gray: np.ndarray, d: PlateDetection, e: Ellipse, tpl: np.ndarray) -> PlateDetection | None:
        """A circle found after an occlusion must also look like our plate, at any rotation."""
        q = Ellipse(d.cx, d.cy, e.rx, e.ry)
        best = max(template_match(gray, tpl, q, a)[0] for a in np.arange(0, 2 * np.pi, np.pi / 12))
        return d if best > 0.35 or d.score > 0.7 else None


def _agrees(a: Ellipse, b: Ellipse, tol: float, at: PlateDetection | None = None) -> bool:
    if at is not None:
        b = b.moved(at.cx, at.cy)
    return math.hypot(a.cx - b.cx, a.cy - b.cy) < tol * b.r + 0.5 and abs(a.r / b.r - 1) < 0.1


def track_all(
    tracker: PlateTracker, anchors: list[Anchor]
) -> tuple[list[Obs], dict[int, tuple[float, float, float]], list[int]]:
    """Track outwards from every anchor; between two anchors both directions run and are joined midway.

    Returns observations, relative flow displacements, and frames where the two directions disagree.
    """
    n = len(tracker.t)
    obs = [Obs() for _ in range(n)]
    rel: dict[int, tuple[float, float, float]] = {}
    clash: list[int] = []
    anchors = sorted(anchors, key=lambda a: a.i)

    def put(o: dict[int, Obs], r: dict[int, tuple[float, float, float]], lo: int, hi: int) -> None:
        for i in range(lo, hi + 1):
            if i in o:
                obs[i] = o[i]
            if i in r and i + 1 <= hi:
                rel[i] = r[i]

    put(*tracker.run(anchors[0], 0), 0, anchors[0].i)
    put(*tracker.run(anchors[-1], n - 1), anchors[-1].i, n - 1)
    for a, b in zip(anchors, anchors[1:], strict=False):
        if b.i - a.i < 2:
            continue
        of, rf = tracker.run(a, b.i - 1)
        ob, rb = tracker.run(b, a.i + 1)
        both = [i for i in range(a.i + 1, b.i) if of[i].e and ob[i].e]
        mid = (a.i + b.i) // 2
        apart = {i: math.hypot(of[i].e.cx - ob[i].e.cx, of[i].e.cy - ob[i].e.cy) / a.e.r for i in both}
        if both:  # join where the two passes agree best
            mid = min(both, key=lambda i: apart[i] + 0.1 * abs(i - mid) / (b.i - a.i))
            if apart[mid] > 0.15:
                clash.append(mid)
        put(of, rf, a.i, mid)
        put(ob, rb, mid + 1, b.i)
        if mid in rf and both and apart[mid] <= 0.15:
            rel[mid] = rf[mid]
        for i in range(a.i + 1, b.i):  # one side lost it, the other did not
            if obs[i].e is None:
                other = ob[i] if i <= mid else of[i]
                if other.e is not None:
                    obs[i] = other
                    r = rb if i <= mid else rf
                    if i in r and obs[i + 1].e is not None and i + 1 < b.i:
                        rel[i] = r[i]
    return obs, rel, clash
