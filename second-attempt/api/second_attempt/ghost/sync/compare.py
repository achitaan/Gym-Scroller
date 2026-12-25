"""compare(): one subject rep against one or more reference reps."""

from __future__ import annotations

import numpy as np

from second_attempt.contracts import Measure, RepOutcome
from second_attempt.ghost.contracts import (
    ChannelName,
    CompareRequest,
    Comparison,
    ComparisonKind,
    Curve,
    DifferenceSummary,
    DivergenceChannel,
    DivergenceEvent,
    LengthUnit,
    ReferenceBand,
    RepRef,
    SyncMode,
)

from . import band as bands
from . import divergence as div
from .alignment import PHASES, Pairing
from .joints import PoseSeries, compare_joints, nn
from .types import GhostCompareError, RepSlice, RepView, Side

AXES = {
    SyncMode.real_time: ("time_s", "Seconds since the start of the lift"),
    SyncMode.position: ("height", "Height, share of the lift"),
    SyncMode.phase: ("phase", "Phase: 0-1 lowering, 1-2 pause, 2-3 lifting"),
    SyncMode.reference_band: ("height", "Height, share of the lift"),
}


# ---------- units ----------
def _plate_factor(s: RepSlice) -> float | None:
    """Factor from the slice's own unit to plate diameters, if known."""
    scale = s.motion.scale
    if scale.unit == "plate":
        return 1.0
    if scale.unit == "m" and s.track.calibration.plate_diameter_m:
        return 1.0 / s.track.calibration.plate_diameter_m
    return None


def _common_unit(subject: RepSlice, refs: list[RepSlice]) -> tuple[LengthUnit, str, list[float]]:
    """Raises when lengths cannot honestly be compared. factors: subject first, then refs."""
    every = [subject, *refs]
    if all(s.motion.scale.unit == "m" for s in every):
        return "m", "Every rep has a reliable metric scale.", [1.0] * len(every)
    factors = [_plate_factor(s) for s in every]
    if all(f is not None for f in factors):
        return (
            "plate",
            (
                "At least one recording has no reliable metric scale, so lengths are in plate "
                "diameters. This assumes plates of the same size in all recordings."
            ),
            factors,
        )
    if len({s.ref.recording_id for s in every}) == 1 and len({s.motion.scale.unit for s in every}) == 1:
        return (
            "px",
            "No scale is available. Pixels are comparable here because all reps come from the "
            "same recording.",
            [1.0] * len(every),
        )
    blind = next(s for s, f in zip(every, factors, strict=True) if f is None)
    raise GhostCompareError(
        "no_common_unit",
        f"{blind.label} has no scale, so its distances cannot be compared with another recording. Mark the "
        "plate edge in that video (or enter the plate diameter), or compare reps within one recording.",
    )


# ---------- helpers ----------
def _name(s: RepSlice) -> str:
    return f"{s.label} (rep {s.ref.rep})"


def _same(a: RepRef, b: RepRef) -> bool:
    return a.recording_id == b.recording_id and a.rep == b.rep


def _split_references(
    subject: RepSlice, refs: list[RepSlice], banded: bool
) -> tuple[list[RepSlice], list[tuple[RepRef, str]]]:
    """Pair modes: any incomparable reference is an error. Band: it is rejected with a reason."""
    keep: list[RepSlice] = []
    rejected: list[tuple[RepRef, str]] = []
    for r in refs:
        why = None
        if r.lift != subject.lift:
            if not banded:
                raise GhostCompareError(
                    "different_lifts",
                    f"{_name(subject)} is a {subject.lift.value} and {_name(r)} is a "
                    f"{r.lift.value}. Pick two reps of the same lift.",
                )
            why = f"Different lift ({r.lift.value})."
        elif _same(r.ref, subject.ref):
            if not banded:
                raise GhostCompareError("same_rep", "A rep cannot be compared with itself. Pick another rep.")
            why = "This is the rep being compared."
        elif banded and any(_same(r.ref, k.ref) for k in keep):
            why = "Listed twice."
        elif banded and r.rep.outcome == RepOutcome.failed:
            why = "Missed rep: a reference band describes completed reps only."
        elif banded:
            try:
                _common_unit(subject, [r])
            except GhostCompareError:
                why = "No scale that can be compared with this recording."
        if why is None:
            keep.append(r)
        else:
            rejected.append((r.ref, why))
    if banded:
        bands.require_enough(len(keep))
    return keep, rejected


def _normalise_heights(sub: RepView, refs: list[RepView], limits: list[str]) -> None:
    """Height 1 is each rep's own lockout. A rep that stopped early borrows the other side's ROM."""
    full = [r.reach for r in refs if not r.stopped]
    for v, other in [(sub, float(np.median(full)) if full else None)] + [
        (r, None if sub.stopped else sub.reach) for r in refs
    ]:
        # an "uncertain" rep that ends clearly short is treated as stopped, too
        if other and v.s.rep.outcome == RepOutcome.uncertain and v.reach < 0.9 * other:
            v.stopped = True
    finished = [v.reach for v in [sub, *refs] if not v.stopped]
    common = float(np.median(finished)) if finished else max(v.reach for v in [sub, *refs])
    for v in [sub, *refs]:
        if not v.stopped:
            continue
        other = common
        if v is sub and refs and not refs[0].stopped and len(refs) == 1:
            other = refs[0].reach
        elif v is not sub and not sub.stopped:
            other = sub.reach
        v.norm = max(other, v.reach)
        if finished:
            limits.append(
                f"{_name(v.s)} did not reach lockout: heights are shares of the completed rep's "
                f"range, and it stops at {100 * v.reach / v.norm:.0f} %."
            )
    if not finished:
        limits.append("Neither rep reached lockout: height 100 % is the highest point either rep reached.")


def _curve(view: RepView, side: Side) -> Curve:
    return Curve(
        ref=view.s.ref,
        label=view.s.label,
        t=nn(side.t),
        x=nn(side.x),
        y=nn(side.y),
        v=nn(side.v),
        a=nn(side.a),
        sigma_pos=nn(side.sp),
        sigma_v=nn(side.sv),
        sigma_a=nn(side.sa),
    )


# ---------- differences ----------
def _scalars(v: RepView) -> dict[str, tuple[float, float, float] | str]:
    """name -> (value, random sigma, scale sensitivity 0/1) or the reason it is missing."""
    rep, f = v.s.rep, v.factor
    t = np.r_[v.cs, v.tt[(v.tt > v.cs) & (v.tt < v.ce)], v.ce]
    s = v.at(t)
    seen = np.isfinite(s.v)
    out: dict[str, tuple[float, float, float] | str] = {}

    def put(name: str, m: Measure, own: float, sigma: float, k: float) -> None:
        value = m.value * k if m.value is not None else own
        out[name] = (value, sigma, 1.0) if np.isfinite(value) else (m.reason or "Not measurable in this rep.")

    if seen.mean() < 0.7:
        why = "The bar was out of sight for too much of the lift."
        return {
            k: why
            for k in (
                "rom",
                "duration",
                "mean_velocity",
                "peak_velocity",
                "drift",
                "peak_acceleration",
                "sticking_velocity",
                "sticking_height",
            )
        }
    sp = float(np.nanmedian(s.sp))
    put("rom", rep.rom, v.reach, sp, f)
    out["duration"] = (v.duration, float(np.hypot(v.boundary, v.boundary)), 0.0)
    mean = out["rom"][0] / v.duration
    put(
        "mean_velocity",
        rep.mean_velocity,
        mean,
        float(np.hypot(sp / v.duration, mean * 1.4 * v.boundary / v.duration)),
        f,
    )
    k = int(np.nanargmax(s.v))
    put("peak_velocity", rep.peak_velocity, float(s.v[k]), float(s.sv[k]), f)
    put("drift", rep.drift, float(np.nanmax(np.abs(s.x))), sp, f)
    k = int(np.nanargmax(s.a))
    out["peak_acceleration"] = (float(s.a[k]), float(s.sa[k]), 1.0)
    st = rep.sticking
    if st is None:
        out["sticking_velocity"] = out["sticking_height"] = "No sticking point was found in one of the reps."
    else:
        q = v.at(np.array([st.min_s]))
        sv = float(q.sv[0]) if np.isfinite(q.sv[0]) else (st.min_velocity.sigma or 0) * f
        out["sticking_velocity"] = (
            (st.min_velocity.value * f, sv, 1.0)
            if st.min_velocity.value is not None
            else (st.min_velocity.reason or "Sticking velocity is not measurable.")
        )
        # the minimum of a flat velocity valley is poorly located: use its width, not the pixel noise
        width = max(0.02, 0.25 * (st.end_height - st.start_height))
        share = v.reach / v.norm  # rep fractions are of its own range
        out["sticking_height"] = (100 * st.min_height * share, 100 * width, 0.0)
    return out


def _differences(
    sub: RepView,
    refs: list[RepView],
    unit: str,
    channels: dict[ChannelName, div.Channel],
    grid_conc: np.ndarray,
    confidence: float,
) -> DifferenceSummary:
    a, bs = _scalars(sub), [_scalars(r) for r in refs]
    many = len(refs) > 1
    same = all(r.s.ref.recording_id == sub.s.ref.recording_id for r in refs)
    units = {
        "rom": unit,
        "duration": "s",
        "mean_velocity": f"{unit}/s",
        "peak_velocity": f"{unit}/s",
        "drift": unit,
        "peak_acceleration": f"{unit}/s^2",
        "sticking_velocity": f"{unit}/s",
        "sticking_height": "% ROM",
    }

    def reference(name: str) -> tuple[float, float] | str:
        got = [b[name] for b in bs if not isinstance(b[name], str)]
        if len(got) < (bands.MIN_REPS if many else 1):
            return next(b[name] for b in bs if isinstance(b[name], str))
        q = np.array([g[0] for g in got])
        if not many:
            return float(q[0]), float(
                np.hypot(got[0][1], 0 if same else got[0][2] * refs[0].sigma_rel * q[0])
            )
        spread = float(bands.robust_sd(q))  # sigma of the median = 1.25 sd / sqrt(n)
        return float(np.median(q)), max(spread, float(np.median([g[1] for g in got]))) * 1.25 / len(q) ** 0.5

    def diff(name: str) -> Measure:
        s, r = a[name], reference(name)
        if isinstance(s, str) or isinstance(r, str):
            return Measure.missing(units[name], s if isinstance(s, str) else r)
        d = s[0] - r[0]
        sc = s[2] * sub.sigma_rel * (d if same else s[0])
        return div.as_measure(d, units[name], float(np.sqrt(s[1] ** 2 + r[1] ** 2 + sc**2)), confidence)

    def percent() -> Measure:
        s, r = a["rom"], reference("rom")
        if isinstance(s, str) or isinstance(r, str) or r[0] <= 0:
            return Measure.missing("%", s if isinstance(s, str) else r if isinstance(r, str) else "No range.")
        q = s[0] / r[0]
        rel = np.sqrt((s[1] / s[0]) ** 2 + (r[1] / r[0]) ** 2 + (0 if same else sub.sigma_rel**2))
        return div.as_measure(100 * (q - 1), "%", float(100 * q * rel), confidence)

    def gap(name: ChannelName, absent: str) -> Measure:
        ch = channels.get(name)
        if ch is None:
            return Measure.missing(unit, absent)
        d = np.where(grid_conc, np.abs(ch.delta), np.nan)
        if not np.isfinite(d).any():
            return Measure.missing(unit, "The two reps share no observed part of the lift.")
        k = int(np.nanargmax(d))
        return div.as_measure(float(ch.delta[k]), unit, float(ch.sigma[k]), confidence)

    return DifferenceSummary(
        rom=diff("rom"),
        rom_percent=percent(),
        duration=diff("duration"),
        mean_velocity=diff("mean_velocity"),
        peak_velocity=diff("peak_velocity"),
        max_vertical_gap=gap(
            ChannelName.vertical,
            "Reps are compared at equal height here; use real time to see the vertical gap.",
        ),
        max_horizontal_gap=gap(ChannelName.horizontal, "Horizontal path not available."),
        drift=diff("drift"),
        peak_acceleration=diff("peak_acceleration"),
        sticking_velocity=diff("sticking_velocity"),
        sticking_height=diff("sticking_height"),
    )


# ---------- words ----------
def _reference_words(kind: ComparisonKind, sub: RepView, ref: RepView, banded: bool) -> str:
    if banded:
        return "your usual range"
    if kind == ComparisonKind.vs_pr:
        return "your PR"
    if sub.s.ref.recording_id == ref.s.ref.recording_id:
        return f"rep {ref.s.ref.rep}"
    if kind == ComparisonKind.success_vs_fail and sub.stopped != ref.stopped:
        return "the missed rep" if ref.stopped else "the completed rep"
    return ref.s.label.strip() or "the reference"


def _headline(e: DivergenceEvent | None, who: str, sub: RepView, ref: RepView) -> str:
    if e is None:
        text = "No sustained difference beyond measurement noise."
        if sub.stopped and sub.reach / sub.norm < 0.97:
            text = (
                f"No sustained difference beyond measurement noise before this rep stops at "
                f"{100 * sub.reach / sub.norm:.0f} % of the way up."
            )
        elif ref.stopped and ref.reach / ref.norm < 0.97:
            text = (
                f"No sustained difference beyond measurement noise before {who} stops at "
                f"{100 * ref.reach / ref.norm:.0f} % of the way up."
            )
        return text
    more = (e.peak_delta.value or 0) > 0
    down = e.phase == "eccentric"
    start = {
        "eccentric": sub.spans().get("eccentric", (sub.start, 0))[0],
        "pause": sub.spans().get("pause", (sub.cs, 0))[0],
        "concentric": sub.cs,
    }[e.phase]
    if e.channel == ChannelName.velocity:
        if down:
            what = f"The bar comes down {'slower' if more else 'faster'} than {who}"
        else:
            what = f"Bar speed {'runs ahead of' if more else 'falls behind'} {who}"
    elif e.channel == ChannelName.vertical:
        what = f"The bar is {'higher' if more else 'lower'} than {who}"
    elif e.channel == ChannelName.horizontal:
        what = f"The bar path moves away from {who}"
    elif e.channel == ChannelName.elapsed:
        what = f"The bar takes {'longer' if more else 'less time'} than {who}"
    else:
        what = f"The bar accelerates {'more' if more else 'less'} than {who}"
    after = max(0.0, e.subject_s - start)
    if e.phase == "concentric" and (e.height or 0) < 0.02 and after < 0.1:
        return f"{what} from the start of the drive."
    if e.phase == "concentric":
        return f"{what} from {100 * (e.height or 0):.0f} % of the way up, {after:.2f} s into the drive."
    return f"{what} from {after:.2f} s into the {'descent' if down else 'pause'}."


# ---------- main ----------
def compare(subject: RepSlice, references: list[RepSlice], request: CompareRequest) -> Comparison:
    if not references:
        raise GhostCompareError("no_reference", "Pick at least one reference rep.")
    mode, banded = request.mode, request.mode == SyncMode.reference_band
    limits: list[str] = []
    kept, rejected = _split_references(subject, references, banded)
    unit, unit_reason, factors = _common_unit(subject, kept)
    sub = RepView(subject, factors[0])
    refs: list[RepView] = []
    for r, f in zip(kept, factors[1:], strict=True):
        try:
            refs.append(RepView(r, f))
        except GhostCompareError as e:
            if not banded:
                raise
            rejected.append((r.ref, e.message))
    if banded:
        bands.require_enough(len(refs))

    # viewing side
    pose_s, pose_r = PoseSeries(sub), [PoseSeries(r) for r in refs]
    unknown = False
    for r, p in zip(refs, pose_r, strict=True):
        if request.mirror_reference is not None:
            r.flip = request.mirror_reference
        elif r.s.ref.recording_id != subject.ref.recording_id:
            a, b = pose_s.facing(subject.lift), p.facing(subject.lift)
            r.flip = a * b == -1
            unknown |= a * b == 0
        r.sign = -1.0 if r.flip else 1.0
    if unknown:
        limits.append(
            "The filming side could not be recognised from the body, so no view was mirrored. If one "
            "video is from the other side, switch on mirroring."
        )
    mirrored = any(r.flip for r in refs)

    _normalise_heights(sub, refs, limits)
    pairs = [Pairing(sub, r, mode) for r in refs]

    # grid and curves
    lo = min(v.start - v.cs for v in [sub, *refs])
    hi = max(v.end - v.cs for v in [sub, *refs])
    lo_hi = {SyncMode.real_time: (lo, hi), SyncMode.phase: (0.0, 3.0)}.get(mode, (0.0, 1.0))
    grid = np.linspace(*lo_hi, request.grid_size)
    t_s = pairs[0].subject_time(grid)
    side_s = sub.at(t_s)
    sides_r = [r.at(p.reference_time(grid, t_s)) for p, r in zip(pairs, refs, strict=True)]

    main = refs[0]
    floor = div.floors(unit, main.norm)
    band_model, used = None, [0]
    if banded:
        used, dropped, notes = bands.reject_outliers(
            refs, sides_r, floor[ChannelName.horizontal], floor[ChannelName.velocity]
        )
        rejected += [(refs[k].s.ref, why) for k, why in dropped]
        limits += notes
        main = refs[used[0]]
        band_model = _band(grid, [refs[k] for k in used], [sides_r[k] for k in used], rejected)
        if len(used) < 6:
            limits.append(
                f"The band rests on {len(used)} reps, so it is widened and only shows large changes."
            )

    channels, onsets = _diverge(sub, refs, pairs, used, mode, grid, side_s, sides_r, floor)
    confidence = _confidence(sub, [refs[k] for k in used])
    events = {}
    main_pair = pairs[used[0]]
    for name, (ch, found, dense) in onsets.items():
        events[name] = (
            _event(name, ch, found, dense, sub, main_pair, grid, unit, confidence) if found else None
        )
    listed = [e for e in events.values() if e is not None]
    earliest = _earliest(listed)

    # same window as the divergence search: from the start of the drive on, also after a missed rep stalls
    conc = np.asarray(t_s) >= sub.cs - 1e-6
    differences = _differences(
        sub, [refs[k] for k in used], unit, {c.name: c for c in channels}, conc, confidence
    )
    if div.start_sigma(sub, [refs[k] for k in used]) > 0.08:
        limits.append(
            "The exact start of the lift is hard to pin down in one of the reps; early differences are "
            "judged with extra uncertainty. Check the start marker if it looks wrong."
        )
    joints = compare_joints(pose_s, [pose_r[k] for k in used], side_s.t, [sides_r[k].t for k in used])
    limits += _limits(sub, refs, mode, unit, joints)
    return Comparison(
        kind=request.kind,
        mode=mode,
        lift=subject.lift,
        axis=AXES[mode][0],
        axis_label=AXES[mode][1],
        grid=grid.tolist(),
        unit=unit,
        unit_reason=unit_reason,
        mirrored=mirrored,
        subject=_curve(sub, side_s),
        references=[_curve(r, s) for r, s in zip(refs, sides_r, strict=True)],
        maps=[p.time_map(lo, hi) for p in pairs],
        band=band_model,
        channels=[
            DivergenceChannel(
                name=c.name,
                unit=div.channel_unit(c.name, unit),
                delta=nn(c.delta),
                sigma=nn(c.sigma),
                z=nn(c.z, 4),
                floor=c.floor,
                onset=events[c.name],
            )
            for c in channels
        ],
        earliest=earliest,
        differences=differences,
        joints=joints,
        headline=_headline(earliest, _reference_words(request.kind, sub, main, banded), sub, main),
        limits=list(dict.fromkeys(limits)),
    )


def _earliest(events: list[DivergenceEvent]) -> DivergenceEvent | None:
    """First onset in raw subject time; ties go to the higher confidence.

    An onset that is much vaguer than another one it cannot be told apart from (within one combined
    sigma) does not win on a coin flip: the sharper onset locates the same departure better.
    """
    if not events:
        return None
    first = min(events, key=lambda e: (round(e.subject_s, 2), -e.confidence))
    sharper = [
        e
        for e in events
        if e.onset_sigma_s < 0.7 * first.onset_sigma_s
        and e.subject_s - first.subject_s < np.hypot(e.onset_sigma_s, first.onset_sigma_s)
    ]
    return min(sharper, key=lambda e: e.subject_s, default=first)


def _phase_index(mode: SyncMode, g: np.ndarray, t: np.ndarray, sub: RepView) -> np.ndarray:
    """0 eccentric, 1 pause, 2 concentric for each sample; -1 when outside."""
    if mode == SyncMode.phase:
        return np.clip(np.floor(g), 0, 2).astype(int)
    out = np.full(len(g), -1)
    for p, name in enumerate(PHASES):
        if name in sub.spans():
            a, b = sub.spans()[name]
            out[np.isfinite(t) & (t >= a - 1e-9) & (t <= b + 1e-9)] = p
    return out


def _band_channels(
    sub: RepView, side: Side, refs: list[RepView], sides: list[Side], floor: dict
) -> list[div.Channel]:
    """Subject minus band median; the spread of the references is their complete error budget."""
    same = all(r.s.ref.recording_id == sub.s.ref.recording_id for r in refs)
    ts = div.passage_sigma(side)
    out = []

    def add(name: ChannelName, q: np.ndarray, rows: list, noise_r: list, noise_s: np.ndarray, *syst) -> None:
        b = bands.curve(np.array(rows), np.array(noise_r))
        d = q - b.med
        scaled = name != ChannelName.elapsed
        sc = sub.sigma_rel * np.abs(d if same else q) if scaled else 0.0
        total = np.sqrt(b.sigma**2 + noise_s**2 + sc**2 + sum(np.square(p) for p in syst))
        # the band spread is one draw per rep: it shifts the whole curve, so it is systematic here
        parts = [b.sigma, *(np.broadcast_to(np.asarray(p, float), d.shape) for p in (sc, *syst))]
        out.append(div.Channel(name, d, total, noise_s, floor[name], parts))

    roll = 0.0 if same else div.ROLL_SIGMA * np.abs(side.y)
    add(
        ChannelName.horizontal,
        side.x,
        [s.x for s in sides],
        [s.sp for s in sides],
        side.sp,
        side.vx * ts,
        roll,
    )
    add(
        ChannelName.elapsed,
        side.t - sub.cs,
        [s.t - r.cs for s, r in zip(sides, refs, strict=True)],
        [np.hypot(div.passage_sigma(s), r.boundary) for s, r in zip(sides, refs, strict=True)],
        ts,
        float(np.hypot(sub.boundary, div.start_sigma(sub, refs))),
    )
    add(ChannelName.velocity, side.v, [s.v for s in sides], [s.sv for s in sides], side.sv, side.a * ts)
    add(
        ChannelName.acceleration, side.a, [s.a for s in sides], [s.sa for s in sides], side.sa, side.jerk * ts
    )
    return out


def _band(
    grid: np.ndarray, refs: list[RepView], sides: list[Side], rejected: list[tuple[RepRef, str]]
) -> ReferenceBand:
    x = bands.curve(np.array([s.x for s in sides]), np.array([s.sp for s in sides]))
    v = bands.curve(np.array([s.v for s in sides]), np.array([s.sv for s in sides]))
    t = bands.curve(
        np.array([s.t - r.cs for s, r in zip(sides, refs, strict=True)]),
        np.array([np.hypot(div.passage_sigma(s), r.boundary) for s, r in zip(sides, refs, strict=True)]),
    )
    return ReferenceBand(
        n=len(refs),
        used=[r.s.ref for r in refs],
        rejected=rejected,
        x_med=nn(x.med),
        x_lo=nn(x.med - x.half),
        x_hi=nn(x.med + x.half),
        v_med=nn(v.med),
        v_lo=nn(v.med - v.half),
        v_hi=nn(v.med + v.half),
        t_med=nn(t.med),
        t_lo=nn(t.med - t.half),
        t_hi=nn(t.med + t.half),
    )


def _diverge(
    sub: RepView,
    refs: list[RepView],
    pairs: list[Pairing],
    used: list[int],
    mode: SyncMode,
    grid: np.ndarray,
    side_s: Side,
    sides_r: list[Side],
    floor: dict,
) -> tuple[list[div.Channel], dict]:
    """Channels on the output grid, and onsets found on the subject's own frame times."""
    banded = mode == SyncMode.reference_band

    def channels(g: np.ndarray, s: Side, rs: list[Side], phase: np.ndarray) -> list[div.Channel]:
        if banded:
            return _band_channels(sub, s, [refs[k] for k in used], rs, floor)
        return div.pair_channels(
            sub, refs[0], mode, s, rs[0], floor, phase if mode == SyncMode.phase else None
        )

    shown = channels(grid, side_s, [sides_r[k] for k in used], _phase_index(mode, grid, side_s.t, sub))

    # dense axis = subject frames, so run lengths and noise correlation live on the raw clock
    segments: list[np.ndarray] = []
    if mode == SyncMode.real_time:
        end = min(sub.end - sub.cs, refs[0].end - refs[0].cs, max(sub.duration, refs[0].duration))
        f = sub.tt[(sub.tt > sub.cs) & (sub.tt < sub.cs + end)] - sub.cs
        segments = [np.r_[0.0, f, end]]
    elif mode == SyncMode.phase:
        for p, name in enumerate(PHASES):
            if name in pairs[0].phase_maps and name != "pause":
                a, b = sub.spans()[name]
                f = sub.tt[(sub.tt > a) & (sub.tt < b)]
                segments.append(p + np.r_[1e-9, (f - a) / (b - a), 1 - 1e-9])
    else:
        top = np.r_[True, np.diff(sub.env) > 1e-12]  # frames that set a new height
        segments = [sub.env[top] / sub.norm]
    span = sum(1 for _ in segments) and sum(
        float(np.ptp(pairs[0].subject_time(np.r_[g[0], g[-1]]))) for g in segments
    )
    z_hi = div.z_threshold(span, len(shown))
    min_run = max(div.MIN_RUN_S, div.MIN_RUN_SHARE * sub.duration)

    onsets: dict = {c.name: (c, None, None) for c in shown}
    order = sorted(segments, key=lambda g: float(pairs[0].subject_time(g[:1])[0]))
    for g in order:
        t = pairs[0].subject_time(g)
        s = sub.at(t)
        r_times = [pairs[k].reference_time(g, t) for k in used]
        rs = [refs[k].at(q) for k, q in zip(used, r_times, strict=True)]
        t_ref = r_times[0] if len(r_times) == 1 else np.median(r_times, axis=0)
        seen = s.observed & np.all([r.observed for r in rs], axis=0)
        for _, ch in zip(shown, channels(g, s, rs, _phase_index(mode, g, t, sub)), strict=True):
            if onsets[ch.name][1] is None:
                found = div.detect(t, ch, min_run, z_hi, seen, sub.blur, t_ref)
                if found is not None:
                    onsets[ch.name] = (ch, found, (g, t))
    return shown, onsets


def _event(
    name: ChannelName,
    ch: div.Channel,
    o: div.Onset,
    dense: tuple[np.ndarray, np.ndarray],
    sub: RepView,
    pair: Pairing,
    grid: np.ndarray,
    unit: str,
    rep_conf: float,
) -> DivergenceEvent:
    g, t = dense
    axis = float(np.interp(o.t, t, g))
    ref_t = float(pair.reference_time(np.array([axis]), np.array([o.t]))[0])
    u = div.channel_unit(name, unit)
    conf = o.confidence * rep_conf
    ok = np.isfinite(ch.delta)
    d0, s0 = (float(np.interp(o.t, t[ok], q[ok])) for q in (ch.delta, ch.sigma))
    spans = sub.spans()
    phase = "concentric"
    for n in ("eccentric", "pause"):
        if n in spans and spans[n][0] - 1e-6 <= o.t <= spans[n][1] and not o.t >= sub.cs > spans[n][0]:
            phase = n
    height = float(np.clip((np.interp(o.t, sub.tt, sub.yy) - sub.y0) / sub.norm, 0, 1))
    return DivergenceEvent(
        channel=name,
        k=int(np.abs(grid - axis).argmin()),
        axis_value=axis,
        subject_s=o.t,
        reference_s=ref_t if np.isfinite(ref_t) else None,
        height=height,
        phase=phase,
        delta=div.as_measure(d0, u, s0, conf),
        peak_delta=div.as_measure(float(ch.delta[o.peak]), u, float(ch.sigma[o.peak]), conf),
        sustained_s=o.sustained,
        onset_sigma_s=o.sigma,
        confidence=float(np.clip(conf, 0, 1)),
    )


def _confidence(sub: RepView, refs: list[RepView]) -> float:
    return float(min(sub.s.rep.confidence, np.median([r.s.rep.confidence for r in refs])))


def _limits(sub: RepView, refs: list[RepView], mode: SyncMode, unit: str, joints: list) -> list[str]:
    out = []
    if mode == SyncMode.real_time:
        out.append(
            "Real time: clocks are matched at the start of the lift, so departures are searched from "
            "there on. Timing at equal height is shown in the position mode."
        )
    elif mode == SyncMode.phase:
        out.append(
            "Phase: moments are matched by the shape of the movement; speeds are the original ones. "
            "Elapsed time counts from the start of each phase."
        )
        missing = [p for p in PHASES if (p in sub.spans()) != (p in refs[0].spans())]
        if missing:
            out.append(f"Only one of the reps has a {' and a '.join(missing)} phase; it is not compared.")
    else:
        out.append("Reps are compared at equal height, so there is no vertical difference by construction.")
    recordings = {v.s.ref.recording_id for v in [sub, *refs]}
    if len(recordings) > 1 and unit != "px":
        rel = max(v.sigma_rel for v in [sub, *refs])
        out.append(
            f"The scale of each recording is known to about {100 * rel:.1f} %; that is part of every "
            "uncertainty shown."
        )
    for v in [sub, *refs]:
        if v.s.rep.needs_review:
            out.append(f"{_name(v.s)}: the rep boundaries need a check; the comparison depends on them.")
        if v.s.track.perspective.yaw_deg and abs(v.s.track.perspective.yaw_deg) > 20:
            out.append(f"{_name(v.s)} was filmed at an angle, which distorts horizontal distances.")
        inside = (v.tt >= v.cs) & (v.tt <= v.ce)
        if inside.any() and v.obs[inside].mean() < 0.9:
            out.append(
                f"{_name(v.s)}: the bar was not visible for {100 * (1 - v.obs[inside].mean()):.0f} % of "
                "the lift. No difference is reported from those moments."
            )
    if joints:
        out.append("Joint angles are 2-D estimates from a pose model (about 5 degrees each).")
    out.append("Differences describe what the bar did, not why.")
    return out
