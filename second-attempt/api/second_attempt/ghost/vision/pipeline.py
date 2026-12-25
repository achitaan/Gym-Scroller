"""track_video: decode, find the working plate, track it, stabilise, calibrate, report doubts."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from second_attempt.contracts import Calibration, Lift, Point2, QualityIssue
from second_attempt.ghost.contracts import (
    OBSERVED,
    CameraReport,
    Corrections,
    GhostFrame,
    GhostTrack,
    PerspectiveReport,
    ReviewSpan,
    TrackState,
)

from . import camera as cam
from .decode import FrameStore, probe_video
from .detectors import PlateDetection, PlateDetector, get_detector
from .ellipse import Ellipse, fit_rim
from .options import TrackOptions
from .perspective import rectify
from .pose import PoseUnavailable, find_pose_model, run_pose
from .smoother import smooth
from .tracker import COAST_S, Anchor, Obs, PlateTracker, choose_path, track_all
from .tracker import Path as PlatePath

MAX_REVIEW = 8
EDGE_FILL_S = 0.3


def track_video(
    path: str | Path,
    *,
    lift: Lift,
    corrections: Corrections | None = None,
    plate_diameter_m: float | None = 0.45,
    options: TrackOptions | None = None,
    progress: Callable[[float], None] | None = None,
) -> GhostTrack:
    """Track the near plate through a clip. ``lift`` is part of the interface; tracking does not use it."""
    corrections = corrections or Corrections()
    options = options or TrackOptions()
    cv2.setNumThreads(2)
    began = time.perf_counter()
    top = 0.0

    def report(v: float) -> None:
        nonlocal top
        if progress and v >= top + 0.005:
            top = v
            progress(min(v, 1.0))

    head = probe_video(path)
    expected = max(1.0, head.fps * head.duration_s)
    if corrections.plate_diameter_m is not None:
        plate_diameter_m = corrections.plate_diameter_m
    detector = get_detector(options)
    issues: list[QualityIssue] = []
    with FrameStore(path, options.max_side, lambda k: report(0.12 * min(k / expected, 1))) as store:
        n = len(store)
        hidden = {
            i for a, b in corrections.lost_spans for i in range(max(0, min(a, b)), min(n - 1, max(a, b)) + 1)
        }
        clicks = [p for p in corrections.points if 0 <= p.i < n]
        hidden -= {p.i for p in clicks}
        t = np.array(store.t)

        chosen, ambiguous, cached, decoys = _scan(store, detector, hidden, lambda v: report(0.12 + 0.18 * v))
        anchors = _anchors(store, detector, chosen, clicks, hidden)
        if not anchors:
            return _nothing_found(store, detector, plate_diameter_m, issues, began)

        steps = 0

        def tick() -> None:
            nonlocal steps
            steps += 1
            report(0.3 + 0.35 * min(1.0, steps / max(n * (1 + (len(anchors) > 1)), 1)))

        guide = _guide(store, chosen, anchors, clicks)
        tracker = PlateTracker(store, detector, hidden, cached, tick, guide, decoys if guide else [])
        obs, rel, clash = track_all(tracker, anchors)
        xy, sigma, r = _solve(t, obs, rel, store.scale)
        gone = _drop_long_gaps(t, obs, hidden)
        xy[gone] = np.nan
        report(0.66)
        spent = time.perf_counter() - began

        poses: list[list[Point2] | None] = [None] * n
        pose_model = None
        if options.pose:
            try:
                model = find_pose_model(options.models)
                if model is None:
                    raise PoseUnavailable(
                        "Pose model file not found. Run: "
                        "python -m second_attempt.ghost.vision.download_models"
                    )
                poses = run_pose(store, xy, r, model, options.pose_stride, lambda v: report(0.66 + 0.24 * v))
                pose_model = "blazepose-full"
                seen = sum(p is not None for p in poses) / n
                if seen < 0.3:
                    issues.append(
                        QualityIssue(
                            code="no_pose",
                            severity="info",
                            message="The lifter's body was only visible in a small part of the "
                            "clip, so joint angles are limited.",
                        )
                    )
            except PoseUnavailable as exc:
                issues.append(
                    QualityIssue(
                        code="no_pose", severity="info", message=f"Joint angles are unavailable. {exc}"
                    )
                )
        again = time.perf_counter()

        full = np.column_stack([store.to_full(xy[:, 0]), store.to_full(xy[:, 1])])
        stable, camera = (
            full,
            CameraReport(compensated=False, max_shift_px=0, residual_px=0, note="Not measured."),
        )
        if options.compensate_camera and n > 1:
            people = [
                None if p is None else np.array([(store.to_small(q.x), store.to_small(q.y)) for q in p])
                for p in poses
            ]
            motion = cam.estimate(store, xy, r, people)
            camera = motion.report
            if motion.failed:
                issues.append(
                    QualityIssue(
                        code="camera_motion",
                        severity="warn",
                        message="Camera movement could not be measured, so it is not removed. "
                        "Prop the phone on something solid.",
                    )
                )
            small = np.einsum("nij,nj->ni", motion.to_ref[:, :, :2], xy) + motion.to_ref[:, :, 2]
            stable = np.column_stack([store.to_full(small[:, 0]), store.to_full(small[:, 1])])
        report(0.97)

        f = store.scale
        rims = np.array(
            [(o.rim.rx * f, o.rim.ry * f, o.rim.major * f) for o in obs if o.rim and o.score > 0.6]
        ).reshape(-1, 3)
        boxes = np.array([(o.box.rx * f, o.box.ry * f) for o in obs if o.box and o.score > 0.5]).reshape(
            -1, 2
        )
        user_r = [p.radius for p in clicks if p.radius]
        rect = rectify(
            rims,
            boxes,
            plate_diameter_m,
            corrections,
            options.correct_perspective,
            float(np.median(user_r)) if user_r else None,
        )
        issues += rect.issues
        flat = rect.apply(stable)

        frames = _frames(t, obs, xy, sigma, full, flat, f, poses)
        coverage = sum(fr.state in OBSERVED for fr in frames) / n
        review = _review(t, frames, obs, clash, ambiguous and not clicks, anchors[0].i, hidden)
        issues += _quality(store, frames, coverage, rect.calibration)
        spent += time.perf_counter() - again
        report(1.0)
        return GhostTrack(
            video=store.meta(),
            calibration=rect.calibration,
            camera=camera,
            perspective=rect.report,
            frames=frames,
            review=review,
            issues=issues,
            coverage=coverage,
            bar_model=detector.name,
            pose_model=pose_model,
            runtime_ms_per_frame=1000 * spent / n,
        )


# ---------- stages ----------
def _scan(
    store: FrameStore, detector: PlateDetector, hidden: set[int], tick: Callable[[float], None]
) -> tuple[PlatePath | None, bool, dict[int, list[PlateDetection]], list[PlateDetection]]:
    """Full-frame detection on frames spread over the clip, then pick the plate that behaves like a bar."""
    n = len(store)
    span = store.t[-1] - store.t[0]
    want = int(np.clip(span * 2, 10, 20)) if detector.pretrained else int(np.clip(span * 4, 16, 36))
    want = min(want, max(4, n // 6))  # short clips: stay inside the time budget
    frames = [
        i for i in sorted(set(np.linspace(0, n - 1, want).round().astype(int).tolist())) if i not in hidden
    ]
    dets = []
    for k, i in enumerate(frames):
        dets.append(detector.detect(store.bgr(i)))
        tick((k + 1) / len(frames))
    best, paths = choose_path([store.t[i] for i in frames], frames, dets, detector.pretrained)
    cached = dict(zip(frames, dets, strict=True)) if detector.pretrained else {}
    ambiguous = best is not None and any(
        p is not best and p.score > 0.8 and not _same(p, best) for p in paths
    )
    decoys = []
    if best is not None and best.travel > 0.6:
        for p in paths:
            if p is not best and p.travel < 0.3 and len(p.dets) >= 3 and not _same(p, best):
                d = list(p.dets.values())
                decoys.append(
                    PlateDetection(
                        float(np.median([q.cx for q in d])),
                        float(np.median([q.cy for q in d])),
                        d[0].rx,
                        d[0].ry,
                    )
                )
    return best, ambiguous, cached, decoys


def _guide(
    store: FrameStore, chosen: PlatePath | None, anchors: list[Anchor], clicks: list
) -> dict[int, PlateDetection]:
    """The whole-clip path steers re-acquisition, unless the user clicked something else."""
    if chosen is None:
        return {}
    size = float(np.median([d.r for d in chosen.dets.values()]))
    for a in anchors if clicks else []:
        near = min(chosen.dets, key=lambda i: abs(i - a.i))
        d = chosen.dets[near]
        reach = 0.5 + 8 * abs(store.t[near] - store.t[a.i])
        if math.hypot(d.cx - a.e.cx, d.cy - a.e.cy) > reach * size or not 0.6 < a.e.r / size < 1.6:
            return {}
    return {i: d for i, d in chosen.dets.items() if d.score > 0.4 and 0.75 < d.r / size < 1.33}


def _same(a: PlatePath, b: PlatePath) -> bool:
    """Two paths on one object (inner and outer ring of the same plate)."""
    common = set(a.dets) & set(b.dets)
    if not common:
        return True
    return (
        float(
            np.median(
                [
                    math.hypot(a.dets[i].cx - b.dets[i].cx, a.dets[i].cy - b.dets[i].cy)
                    / max(a.dets[i].r, b.dets[i].r)
                    for i in common
                ]
            )
        )
        < 0.5
    )


def _ellipse(gray: np.ndarray, d: PlateDetection) -> Ellipse:
    """Detector box, sharpened to the rim where the rim is clearly visible."""
    e = Ellipse(d.cx, d.cy, d.rx, d.ry)
    fit = fit_rim(gray, e, 0.1)
    if (
        fit
        and fit.coverage >= 0.5
        and fit.arc >= 0.8
        and math.hypot(fit.ellipse.cx - d.cx, fit.ellipse.cy - d.cy) < 0.1 * d.r
    ):
        return fit.ellipse
    return e


def _anchors(
    store: FrameStore, detector: PlateDetector, chosen: PlatePath | None, clicks: list, hidden: set[int]
) -> list[Anchor]:
    if not clicks:
        if chosen is None:
            return []
        radius = float(np.median([d.r for d in chosen.dets.values()]))
        n = len(store)

        def fitness(i: int) -> float:  # confident, typical size, complete rim, away from the border
            d = chosen.dets[i]
            fit = fit_rim(store.gray(i), Ellipse(d.cx, d.cy, d.rx, d.ry), 0.1)
            cut = d.cx - d.rx < 0 or d.cy - d.ry < 0 or d.cx + d.rx > store.w or d.cy + d.ry > store.h
            return (
                d.score
                + 0.5 * (fit.coverage if fit else 0)
                - 2 * abs(math.log(d.r / radius))
                - 0.5 * cut
                - 0.1 * abs(i / n - 0.5)
            )

        i = max(chosen.dets, key=fitness)
        return [Anchor(i, _ellipse(store.gray(i), chosen.dets[i]))]
    out = []
    for p in sorted({c.i: c for c in clicks}.values(), key=lambda c: c.i):
        x, y = store.to_small(p.x), store.to_small(p.y)
        if p.radius:
            rx = ry = p.radius / store.scale
        else:
            found = [d for d in detector.detect(store.bgr(p.i)) if math.hypot(d.cx - x, d.cy - y) < 0.5 * d.r]
            if found:
                d = _ellipse(store.gray(p.i), max(found, key=lambda q: q.score))
                rx, ry = d.rx, d.ry
            elif chosen is not None:
                near = min(chosen.dets, key=lambda i: abs(i - p.i))
                rx, ry = chosen.dets[near].rx, chosen.dets[near].ry
            else:
                rx = ry = _radius_from_click(store.gray(p.i), x, y)
        out.append(Anchor(p.i, Ellipse(x, y, rx, ry), manual=True))
    return out


def _radius_from_click(gray: np.ndarray, x: float, y: float) -> float:
    """Best concentric rim around a clicked centre."""
    side = max(gray.shape)
    best, best_v = 0.08 * side, 0.0
    for r in np.geomspace(0.03 * side, 0.25 * side, 24):
        fit = fit_rim(gray, Ellipse(x, y, r, r), 0.07)
        if fit and math.hypot(fit.ellipse.cx - x, fit.ellipse.cy - y) < 0.12 * r:
            v = fit.coverage * fit.arc * r**0.3
            if v > best_v:
                best, best_v = fit.ellipse.r, v
    return best


def _solve(t: np.ndarray, obs: list[Obs], rel: dict, scale: float) -> tuple[np.ndarray, np.ndarray, float]:
    r = float(np.median([o.e.r for o in obs if o.e]))
    # box centres and rim centres differ by a constant (the box also spans plates behind); remove it
    pairs = np.array([(o.box.cx - o.rim.cx, o.box.cy - o.rim.cy) for o in obs if o.box and o.rim])
    have_rim = np.mean([o.rim is not None for o in obs if o.e]) > 0.5
    bias = np.median(pairs, 0) if len(pairs) >= 3 and have_rim else np.zeros(2)
    if len(pairs) >= 3 and not have_rim:
        rim_bias = -np.median(pairs, 0)
    else:
        rim_bias = np.zeros(2)
    absolute = []
    for o in obs:
        row = []
        for x, y, s, kind in o.absolute:
            b = bias if kind == "box" else rim_bias if kind == "rim" else (0, 0)
            row.append((x - b[0], y - b[1], s))
        absolute.append(row)
    xy, sigma = smooth(t, absolute, rel, accel_sigma=25 * r)
    return xy, np.maximum(sigma, 0.25), r


def _drop_long_gaps(t: np.ndarray, obs: list[Obs], hidden: set[int]) -> np.ndarray:
    """Gaps up to COAST_S stay as predictions; anything longer, and the clip ends, become lost."""
    n = len(obs)
    seen = np.array([o.e is not None for o in obs])
    lost = np.zeros(n, bool)
    for a, b in _runs(~seen):
        inner = a > 0 and b < n - 1
        length = t[min(b + 1, n - 1)] - t[max(a - 1, 0)]
        for i in range(a, b + 1):
            edge = min(t[i] - t[a - 1] if a > 0 else math.inf, t[b + 1] - t[i] if b < n - 1 else math.inf)
            lost[i] = i in hidden or ((not inner or length > COAST_S) and edge > EDGE_FILL_S)
    for i in range(n):
        if not seen[i]:
            obs[i].state = TrackState.lost if lost[i] else TrackState.predicted
    return lost


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    d = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    return list(zip(np.nonzero(d == 1)[0].tolist(), (np.nonzero(d == -1)[0] - 1).tolist(), strict=True))


def _frames(t, obs, xy, sigma, full, flat, scale, poses) -> list[GhostFrame]:
    shape = None
    first = next(o.e for o in obs if o.e)
    out = []
    for i, o in enumerate(obs):
        shape = o.e or shape or first
        if o.state is TrackState.lost or not np.isfinite(xy[i]).all():
            out.append(GhostFrame(i=i, t=float(t[i]), x=None, y=None, pose=poses[i]))
            continue
        s = float(sigma[i]) * scale
        score = o.score
        if o.state is TrackState.predicted:
            s = max(s, 0.03 * shape.r * scale)
            score = min(score, 0.25)
        out.append(
            GhostFrame(
                i=i,
                t=float(t[i]),
                x=float(full[i, 0]),
                y=float(full[i, 1]),
                sx=shape.rx * scale,
                sy=shape.ry * scale,
                sigma_px=s,
                score=float(np.clip(score, 0, 1)),
                state=o.state,
                cx=float(flat[i, 0]),
                cy=float(flat[i, 1]),
                pose=poses[i],
            )
        )
    return out


def _review(
    t,
    frames: list[GhostFrame],
    obs: list[Obs],
    clash: list[int],
    ambiguous: bool,
    seed: int,
    hidden: set[int],
) -> list[ReviewSpan]:
    n = len(frames)
    spans: list[tuple[int, int, str, int, float]] = []  # start, end, reason, suggested, weight
    state = [f.state for f in frames]
    user = {i for i in range(n) if state[i] is TrackState.manual} | hidden
    for a, b in _runs(np.array([s in (TrackState.predicted, TrackState.lost) for s in state])):
        if t[b] - t[a] < 0.12 or all(i in hidden for i in range(a, b + 1)):
            continue
        lost = any(s is TrackState.lost for s in state[a : b + 1])
        spans.append((a, b, "lost" if lost else "occluded", (a + b) // 2, 2 + t[b] - t[a]))
    low = np.array([f.score < 0.55 and f.state in (TrackState.tracked, TrackState.detected) for f in frames])
    for a, b in _runs(low):
        if t[b] - t[a] >= 0.15:
            spans.append(
                (a, b, "low_score", min(range(a, b + 1), key=lambda i: frames[i].score), 1 + t[b] - t[a])
            )
    for i in [k for k, o in enumerate(obs) if o.jump] + clash:
        spans.append((max(0, i - 2), min(n - 1, i + 2), "jump", i, 2.5))
    spans = [s for s in spans if not any(s[0] <= u <= s[1] for u in user) or s[4] > 2.3]
    spans.sort()
    merged: list[tuple[int, int, str, int, float]] = []
    for s in spans:
        if merged and t[s[0]] - t[merged[-1][1]] < 0.4:
            m = merged[-1]
            lead = m if m[4] >= s[4] else s
            merged[-1] = (m[0], max(m[1], s[1]), lead[2], lead[3], max(m[4], s[4]))
        else:
            merged.append(s)
    keep = sorted(sorted(merged, key=lambda s: -s[4])[: MAX_REVIEW - ambiguous])
    out = [ReviewSpan(start_i=a, end_i=b, reason=r, suggested_i=i) for a, b, r, i, _ in keep]
    if ambiguous:
        out.insert(0, ReviewSpan(start_i=0, end_i=n - 1, reason="ambiguous", suggested_i=seed))
    return out


def _quality(
    store: FrameStore, frames: list[GhostFrame], coverage: float, cal: Calibration
) -> list[QualityIssue]:
    out = []
    if store.t[-1] - store.t[0] < 1.0:
        out.append(
            QualityIssue(
                code="short_clip",
                severity="warn",
                message="The clip is under a second long. Film the whole rep.",
            )
        )
    if coverage < 0.8:
        out.append(
            QualityIssue(
                code="low_coverage",
                severity="warn" if coverage > 0.3 else "blocking",
                message=f"The plate was seen in {coverage:.0%} of the frames. Click it in the marked "
                "spots, or film with nothing between the camera and the bar end.",
            )
        )
    if cal.method == "none":
        why = (
            "The plate diameter is unknown"
            if cal.plate_diameter_m is None
            else "The plate size could not be read"
        )
        out.append(
            QualityIssue(
                code="no_scale", severity="info", message=f"{why}, so distances are not shown in metres."
            )
        )
    return out


def _nothing_found(
    store: FrameStore,
    detector: PlateDetector,
    plate_m: float | None,
    issues: list[QualityIssue],
    began: float,
) -> GhostTrack:
    n = len(store)
    issues.append(
        QualityIssue(
            code="low_coverage",
            severity="blocking",
            message="No barbell plate was found. Click the centre of the plate nearest the camera.",
        )
    )
    issues.append(
        QualityIssue(code="no_scale", severity="info", message="No plate, so no distances in metres.")
    )
    return GhostTrack(
        video=store.meta(),
        calibration=Calibration(method="none", plate_diameter_m=plate_m),
        camera=CameraReport(compensated=False, max_shift_px=0, residual_px=0, note="Not measured."),
        perspective=PerspectiveReport(corrected=False, method="none"),
        frames=[GhostFrame(i=i, t=store.t[i], x=None, y=None) for i in range(n)],
        review=[ReviewSpan(start_i=0, end_i=n - 1, reason="lost", suggested_i=n // 2)],
        issues=issues,
        coverage=0.0,
        bar_model=detector.name,
        runtime_ms_per_frame=1000 * (time.perf_counter() - began) / n,
    )
