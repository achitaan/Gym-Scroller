"""Synchronisation. Everything here produces raw-time correspondences and nothing else.

No function in this file returns velocity or acceleration; those are looked up afterwards at the raw
times (contract invariant 2). A warp therefore can never change a physical quantity.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from second_attempt.ghost.contracts import RepRef, SyncMode, TimeMap

from .types import RepView, first_passage

PHASES = ("eccentric", "pause", "concentric")
DTW_POINTS = 100
DTW_BAND = 0.25  # Sakoe-Chiba half width, share of the phase
MAX_SLOPE = 4  # one rep may locally be up to 4 times slower (after duration scaling): a real stall is
DTW_DIAGONAL = 0.05  # cost per unit of normalised time off the diagonal: breaks ties in flat stretches
HEIGHT_WEIGHT = 6.0  # height decides; speed shape resolves what height cannot (stalls, turning points)

MapFn = Callable[[np.ndarray], np.ndarray]


# ---------- DTW ----------
def dtw_path(
    a: np.ndarray, b: np.ndarray, band: float = DTW_BAND, diagonal: float = DTW_DIAGONAL
) -> tuple[np.ndarray, np.ndarray]:
    """Constrained DTW of two (n, features) arrays of equal length.

    Steps (1,1), (1,q), (q,1) with q <= MAX_SLOPE bound the local slope; endpoints are pinned; cells further
    than ``band * n`` from the diagonal are never evaluated, so the cost is O(n * w).
    """
    n = len(a)
    if len(b) != n or n < 2:
        raise ValueError("dtw_path needs two equally long sequences")
    w = max(2, int(np.ceil(band * n)))
    off = np.arange(-w, w + 1)
    size = len(off)
    inf = np.inf
    j_all = np.arange(n)[:, None] + off[None, :]
    valid = (j_all >= 0) & (j_all < n)
    d = np.sqrt(((a[:, None, :] - b[np.clip(j_all, 0, n - 1)]) ** 2).sum(-1))
    d = np.where(valid, d + diagonal * np.abs(off)[None, :] / n, inf)
    e = MAX_SLOPE
    pad = np.full((n, size + 2 * e), inf)  # column c of row i holds j = i + off[c - e]
    pad[:, e:-e] = d
    cost = np.full((n, size + 2 * e), inf)
    step = np.zeros((n, size), np.int8)
    cost[0, e + w] = d[0, w]
    c = np.arange(e, size + e)
    unreachable = np.full(size, inf)
    # a step costs (di + dj) times the mean cell cost along it, so no path is cheaper for being shorter
    moves = [(1, 1), *((1, q) for q in range(2, e + 1)), *((q, 1) for q in range(2, e + 1))]
    for i in range(1, n):
        here = pad[i, c]
        options = [cost[i - 1, c] + 2 * here]
        run = here
        for q in range(2, e + 1):  # reference moves q samples via (i, j-1), (i, j-2), ...
            run = run + pad[i, c - q + 1]
            options.append(cost[i - 1, c - q + 1] + (1 + q) / q * run)
        run = here
        for q in range(2, e + 1):  # subject moves q samples via (i-1, j), (i-2, j), ...
            if i < q:
                options.append(unreachable)
                continue
            run = run + pad[i - q + 1, c + q - 1]
            options.append(cost[i - q, c + q - 1] + (1 + q) / q * run)
        table = np.stack(options)
        step[i] = table.argmin(0)
        cost[i, c] = table.min(0)
    i, j = n - 1, n - 1
    path = [(i, j)]
    while (i, j) != (0, 0):
        di, dj = moves[step[i, j - i + w]]
        i, j = i - di, j - dj
        path.append((i, j))
    p = np.array(path[::-1])
    return p[:, 0], p[:, 1]


def _features(view: RepView, t: np.ndarray, falling: bool) -> np.ndarray:
    """Shape only: height over its range and velocity over its peak.

    Normalised by range, not by mean and standard deviation: a mean depends on the whole phase, so a
    late slowdown would shift the features, and with them the pairing, from the very start.
    """
    sign = -1.0 if falling else 1.0
    y = np.interp(t, view.tt, view.yy)
    v = sign * np.interp(t, view.tt, np.asarray(view.s.motion.vy, float))  # lookup, raw clock
    h = (y - y.min()) / max(float(np.ptp(y)), 1e-9)
    return np.stack([HEIGHT_WEIGHT * h, v / max(float(np.abs(v).max()), 1e-9)], axis=1)


def _dtw_map(
    sub: RepView, ref: RepView, s_span: tuple[float, float], r_span: tuple[float, float], falling: bool
) -> MapFn:
    ts, tr = np.linspace(*s_span, DTW_POINTS), np.linspace(*r_span, DTW_POINTS)
    i, j = dtw_path(_features(sub, ts, falling), _features(ref, tr, falling))
    jj = np.interp(np.arange(DTW_POINTS), i, j)
    # remove the staircase of the integer path; the kernel shrinks at the pinned ends
    half = 4
    k = np.minimum(np.minimum(np.arange(DTW_POINTS), np.arange(DTW_POINTS)[::-1]), half)
    cum = np.r_[0.0, np.cumsum(jj)]
    idx = np.arange(DTW_POINTS)
    jj = (cum[idx + k + 1] - cum[idx - k]) / (2 * k + 1)
    jj = np.maximum.accumulate(jj)
    return lambda s: np.interp(s, ts, np.interp(jj, idx, tr))


def _linear_map(s_span: tuple[float, float], r_span: tuple[float, float]) -> MapFn:
    return lambda s: np.interp(s, s_span, r_span)


# ---------- pairing ----------
class Pairing:
    """Subject <-> one reference under one sync mode: axis -> raw times, and subject time -> both."""

    def __init__(self, sub: RepView, ref: RepView, mode: SyncMode) -> None:
        self.sub, self.ref, self.mode = sub, ref, mode
        self.phase_maps: dict[str, MapFn] = {}
        self.ref_conc_end = ref.t_peak
        self.s_spans, self.r_spans = sub.spans(), ref.spans()
        if mode == SyncMode.phase:
            for name in PHASES:
                if name not in self.s_spans or name not in self.r_spans:
                    continue
                ss, rs = self.s_spans[name], self.r_spans[name]
                if name == "concentric":
                    # one rep stops early: match only the part of the lift both reps performed
                    level = min(sub.reach / sub.norm, ref.reach / ref.norm)
                    if level < 0.97:
                        if sub.reach / sub.norm > level:
                            ss = (ss[0], float(sub.time_at_height(np.array([level]))[0]))
                        if ref.reach / ref.norm > level:
                            rs = (rs[0], float(ref.time_at_height(np.array([level]))[0]))
                    self.s_spans[name], self.r_spans[name] = self.s_spans[name], rs
                    self.matched_end = ss[1]
                if name == "pause":
                    self.phase_maps[name] = _linear_map(ss, rs)
                else:
                    self.phase_maps[name] = _dtw_map(sub, ref, ss, rs, falling=name == "eccentric")

    # axis -> raw time -------------------------------------------------------
    def subject_time(self, g: np.ndarray) -> np.ndarray:
        if self.mode == SyncMode.real_time:
            return self.sub.cs + g
        if self.mode != SyncMode.phase:
            return self.sub.time_at_height(g)
        out = np.full(len(g), np.nan)
        for p, name in enumerate(PHASES):
            if name in self.s_spans:
                a, b = self.s_spans[name]
                sel = (g >= p) & ((g < p + 1) if p < 2 else (g <= p + 1))
                out[sel] = a + (g[sel] - p) * (b - a)
        return out

    def reference_time(self, g: np.ndarray, s: np.ndarray) -> np.ndarray:
        """Raw reference time for axis values g whose subject raw times are s."""
        if self.mode == SyncMode.real_time:
            return self.ref.cs + g
        if self.mode != SyncMode.phase:
            return self.ref.time_at_height(g)
        out = np.full(len(g), np.nan)
        for p, name in enumerate(PHASES):
            if name in self.phase_maps:
                sel = (g >= p) & ((g < p + 1) if p < 2 else (g <= p + 1)) & np.isfinite(s)
                if name == "concentric":
                    sel &= s <= self.matched_end + 1e-9
                out[sel] = self.phase_maps[name](s[sel])
        return out

    # playback ---------------------------------------------------------------
    def time_map(self, lo: float, hi: float) -> TimeMap:
        """lo/hi: seconds relative to the concentric start that playback has to cover (real_time)."""
        sub, ref = self.sub, self.ref
        s0, s1 = sub.start, sub.end
        if self.mode == SyncMode.real_time:
            limit = max(sub.s.track.video.duration_s, float(sub.tt[-1]), sub.end)
            s0, s1 = max(0.0, min(s0, sub.cs + lo)), min(limit, max(s1, sub.cs + hi))
        marks = [s0, s1, sub.cs, sub.ce, sub.t_peak, ref.start - ref.cs + sub.cs, ref.end - ref.cs + sub.cs]
        marks += [q for span in self.s_spans.values() for q in span]
        inside = sub.tt[(sub.tt > s0) & (sub.tt < s1)]
        s = np.unique(np.r_[inside, [q for q in marks if s0 <= q <= s1]])
        s = s[np.r_[True, np.diff(s) > 1e-6]]
        if self.mode == SyncMode.real_time:
            r = s - sub.cs + ref.cs
            held = (r < ref.start - 1e-6) | (r > ref.end + 1e-6)
            r = np.clip(r, ref.start, ref.end)
        else:
            r, held = self._piecewise(s)
        return _to_map(ref.s.ref, s, r, held)

    def _piecewise(self, s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        sub, ref = self.sub, self.ref
        ss, rs = sub.spans(), ref.spans()
        r, held = np.full(len(s), np.nan), np.zeros(len(s), bool)
        # concentric
        c0, c1 = sub.cs, (sub.ce if sub.completed else sub.t_peak)
        sel = (s >= c0) & (s <= c1)
        if self.mode == SyncMode.phase:
            r[sel] = self.phase_maps["concentric"](s[sel])
            held |= sel & (s > self.matched_end + 1e-6)
        else:
            q = ref.time_at_height(sub.height_at_time(s[sel]))
            held[np.flatnonzero(sel)[~np.isfinite(q)]] = True
            r[sel] = np.where(np.isfinite(q), q, ref.t_peak)
        # when either rep stops early, there is nothing to match afterwards
        stops = min(sub.reach / sub.norm, ref.reach / ref.norm) < 0.97
        last_r = float(np.max(r[sel])) if sel.any() else ref.cs
        ecc_first = "eccentric" in ss and ss["eccentric"][0] < sub.cs
        r_ecc_first = "eccentric" in rs and rs["eccentric"][0] < ref.cs
        # before the concentric
        pre = s < c0
        if ecc_first and r_ecc_first:
            (a, b), (ra, rb) = ss["eccentric"], rs["eccentric"]
            lead = pre & (s < a)
            r[lead] = ra + s[lead] - a
            held |= lead & (r < ref.start - 1e-6)
            e = pre & (s >= a) & (s <= b)
            r[e] = self._eccentric((a, b), (ra, rb))(s[e])
            gap = pre & (s > b)
            r[gap] = _linear_map((b, c0), (rb, ref.cs))(s[gap])
            if ref.cs - rb < 0.02 and c0 - b > 0.05:  # subject pauses, reference does not
                held |= gap
        else:
            r[pre] = ref.cs + s[pre] - c0
            held |= pre & (r < ref.start - 1e-6)
        # after the concentric
        post = s > c1
        if stops:
            r[post], held[post] = last_r, True
        elif post.any():
            if "eccentric" in ss and "eccentric" in rs and not ecc_first and not r_ecc_first:
                (a, b), (ra, rb) = ss["eccentric"], rs["eccentric"]
                hold = post & (s < a)
                r[hold] = _linear_map((c1, max(a, c1 + 1e-6)), (ref.ce, max(ra, ref.ce)))(s[hold])
                e = post & (s >= a) & (s <= b)
                r[e] = self._eccentric((a, b), (ra, rb))(s[e])
                tail = post & (s > b)
                r[tail] = rb + s[tail] - b
            else:
                r[post] = ref.ce + s[post] - c1
            held |= post & (r > ref.end + 1e-6)
        r = np.maximum.accumulate(np.clip(r, ref.start, ref.end))
        return r, held

    def _eccentric(self, s_span: tuple[float, float], r_span: tuple[float, float]) -> MapFn:
        if self.mode == SyncMode.phase and "eccentric" in self.phase_maps:
            return self.phase_maps["eccentric"]

        def drop(view: RepView, span: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
            t = np.r_[span[0], view.tt[(view.tt > span[0]) & (view.tt < span[1])], span[1]]
            y = np.interp(t, view.tt, view.yy)
            d = y[0] - y
            return t, d / max(float(d.max()), 1e-9)

        (ts, ds), (tr, dr) = drop(self.sub, s_span), drop(self.ref, r_span)
        env = np.maximum.accumulate(ds)
        return lambda s: first_passage(tr, dr, np.interp(s, ts, env))


def _to_map(ref: RepRef, s: np.ndarray, r: np.ndarray, held: np.ndarray) -> TimeMap:
    return TimeMap(reference=ref, s_t=s.tolist(), r_t=r.tolist(), held=held.tolist())
