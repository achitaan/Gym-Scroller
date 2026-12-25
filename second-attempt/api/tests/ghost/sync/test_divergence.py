from __future__ import annotations

import time
from functools import cache

import numpy as np
import pytest
from conftest import rep_slice, request, truth

from second_attempt.contracts import Lift
from second_attempt.ghost.contracts import ChannelName
from second_attempt.ghost.sync import GhostCompareError, compare
from second_attempt.ghost.sync.band import curve, robust_sd
from second_attempt.ghost.sync.divergence import Channel, detect

MODES = ["real_time", "position", "phase"]


@cache
def noisy(rec, seed, **kw):
    """One filmed rep with everything that varies between two films of the same truth."""
    rng = np.random.default_rng(seed)
    return rep_slice(
        rec=rec,
        seed=seed,
        jitter=0.02,
        scale_error=float(rng.normal(0, 0.015)),
        fps=float(rng.choice([30.0, 60.0])),
        noise=float(rng.uniform(0.3, 1.2)),
        **kw,
    )


def test_false_alarm_rate():
    n, hits = 40, dict.fromkeys([*MODES, "reference_band"], 0)
    for k in range(n):
        s, refs = noisy("s", 10 * k), [noisy(f"r{i}", 10 * k + 1 + i) for i in range(4)]
        for mode in hits:
            use = refs if mode == "reference_band" else refs[:1]
            c = compare(s, use, request(s, use, mode))
            hits[mode] += c.earliest is not None
            assert (c.headline == "No sustained difference beyond measurement noise.") == (c.earliest is None)
    assert max(hits.values()) <= 0.05 * n, hits


@pytest.mark.parametrize("mode", [*MODES, "reference_band"])
@pytest.mark.parametrize(
    ("kw", "want"),
    [
        (dict(slow_from=0.8, slow_by=0.25), {"velocity", "vertical", "elapsed"}),
        (dict(drift_from=0.5, drift=0.05), {"horizontal"}),
    ],
)
def test_onset_is_found_where_it_was_injected(mode, kw, want):
    true = truth(**kw).onset
    err, sig = [], []
    for k in range(12):
        s, refs = noisy("s", 10 * k, **kw), [noisy(f"r{i}", 10 * k + 1 + i) for i in range(4)]
        use = refs if mode == "reference_band" else refs[:1]
        e = compare(s, use, request(s, use, mode, "vs_pr")).earliest
        assert e is not None and e.channel.value in want
        assert e.phase == "concentric" and e.sustained_s >= 0.1 and 0 < e.confidence <= 1
        err.append(e.subject_s - true)
        sig.append(e.onset_sigma_s)
    err, sig = np.array(err), np.array(sig)
    assert abs(np.median(err)) < 0.08, err
    assert np.mean(np.abs(err) < 2.5 * sig) >= 0.8, (err, sig)


def test_event_targets_and_headline():
    s, r = (
        rep_slice(rec="a", seed=1, t0=7.0, slow_from=0.6, slow_by=0.25),
        rep_slice(rec="b", seed=2, t0=30.0),
    )
    c = compare(s, [r], request(s, [r], "position", "vs_pr"))
    e = c.earliest
    first = min((ch.onset for ch in c.channels if ch.onset), key=lambda q: q.subject_s)
    assert e == first or e.subject_s - first.subject_s < np.hypot(e.onset_sigma_s, first.onset_sigma_s)
    assert s.rep.concentric.start_s < e.subject_s < s.rep.concentric.end_s
    assert r.rep.concentric.start_s < e.reference_s < r.rep.concentric.end_s
    assert c.grid[e.k] == pytest.approx(e.axis_value, abs=0.006)
    assert e.height == pytest.approx(e.axis_value, abs=0.02)
    assert e.peak_delta.value < -0.1 and e.peak_delta.sigma > 0
    assert c.headline.startswith("Bar speed falls behind your PR from ") and "into the drive." in c.headline
    assert ChannelName.vertical not in {ch.name for ch in c.channels}
    assert c.differences.duration.value > 0.2 and c.differences.max_vertical_gap.value is None
    assert c.differences.mean_velocity.value < -0.05


def test_gap_cannot_start_or_sustain():
    t = np.arange(0, 2, 1 / 30)
    d = np.where((t > 0.5) & (t < 0.75), 0.4, 0.0)
    base = dict(sigma=np.full(len(t), 0.03), noise=np.full(len(t), 0.03), floor=0.06)
    assert detect(t, Channel(ChannelName.velocity, d, **base), 0.1, 3.5) is not None
    # same data, but the difference was only ever interpolated or absent
    assert detect(t, Channel(ChannelName.velocity, d, **base), 0.1, 3.5, d == 0) is None
    holes = np.where(d > 0, np.nan, d)
    assert detect(t, Channel(ChannelName.velocity, holes, **base), 0.1, 3.5) is None
    # two short stretches on either side of a hole do not add up to a long one
    split = d.copy()
    split[(t > 0.57) & (t < 0.69)] = np.nan
    assert detect(t, Channel(ChannelName.velocity, split, **base), 0.1, 3.5) is None


def test_long_gap_gives_none_not_numbers():
    kw = dict(slow_from=0.5, slow_by=0.25)
    s, r = rep_slice(rec="a", gap=(0.45, 1.0), **kw), rep_slice(rec="b", seed=2)
    c = compare(s, [r], request(s, [r], "real_time"))
    g = np.array(c.grid)
    hole = (g > 0.5) & (g < 0.95)
    for ch in c.channels:
        assert all(v is None for v, h in zip(ch.delta, hole, strict=True) if h)
        if ch.onset:
            assert not 0.48 < ch.onset.subject_s - s.rep.concentric.start_s < 0.95
    assert any("not visible" in q for q in c.limits)


def test_scale_error_cancels_inside_one_recording():
    a = rep_slice(rec="a", seed=1, sigma_rel=0.04)
    same, other = (
        rep_slice(rec="a", rep=2, seed=2, sigma_rel=0.04),
        rep_slice(rec="b", seed=2, sigma_rel=0.04),
    )
    s1 = compare(a, [same], request(a, [same], "real_time")).differences
    s2 = compare(a, [other], request(a, [other], "real_time")).differences
    assert s1.rom.sigma < 0.3 * s2.rom.sigma
    assert s2.rom.sigma == pytest.approx(0.55 * 0.04 * 2**0.5, rel=0.2)


# ---------- band ----------
def test_band_needs_three():
    s, refs = rep_slice(rec="s"), [rep_slice(rec=f"r{i}", seed=i) for i in range(2)]
    refs.append(rep_slice(rec="x", stop_at=0.6))
    with pytest.raises(GhostCompareError) as e:
        compare(s, refs, request(s, refs, "reference_band"))
    assert e.value.code == "too_few_references" and "at least 3" in e.value.message
    assert isinstance(e.value, ValueError)


def test_band_rejects_with_reasons():
    s = rep_slice(rec="s", seed=99)
    refs = [rep_slice(rec=f"r{i}", seed=i, con_s=1.35 + 0.03 * i) for i in range(6)]
    refs += [
        rep_slice(rec="short", rom=0.40, seed=20),
        rep_slice(rec="drift", drift_from=0.1, drift=0.15, seed=21),
        rep_slice(rec="miss", stop_at=0.6),
        rep_slice(rec="dl", lift=Lift.deadlift),
        s,
    ]
    c = compare(s, refs, request(s, refs, "reference_band"))
    why = {r.recording_id: t for r, t in c.band.rejected}
    assert set(why) == {"short", "drift", "miss", "dl", "s"}
    assert "range of motion" in why["short"] and "Outlier" in why["drift"] and "Different lift" in why["dl"]
    assert c.band.n == 6 == len(c.band.used)
    assert [m.reference for m in c.maps] == [r.ref for r in c.references]
    assert c.earliest is None


def test_band_covers_a_new_rep_from_the_same_lifter():
    rng = np.random.default_rng(0)
    for n in (3, 5, 10):
        inside = []
        for _ in range(400):
            rows = rng.normal(0, 1, (n, 1)) + rng.normal(0, 0.05, (n, 40))
            b = curve(rows, np.full((n, 40), 0.05))
            inside.append(np.mean(np.abs(rng.normal() - b.med) <= b.half))
        assert np.mean(inside) > 0.88, (n, np.mean(inside))
    q = rng.normal(0, 2, (5, 20000))
    assert robust_sd(q).mean() == pytest.approx(2, rel=0.05)


def test_runtime():
    s = rep_slice(rec="s", facing=1)
    refs = [rep_slice(rec=f"r{i}", seed=i, facing=1) for i in range(20)]
    compare(s, refs[:1], request(s, refs[:1], "phase"))
    t = time.perf_counter()
    compare(s, refs[:1], request(s, refs[:1], "phase"))
    assert time.perf_counter() - t < 0.15 * 3  # target 0.15 s; slack for a busy CI machine
    t = time.perf_counter()
    compare(s, refs, request(s, refs, "reference_band"))
    assert time.perf_counter() - t < 1.0 * 3


@pytest.mark.parametrize("mode", MODES)
def test_swapping_subject_and_reference_keeps_the_difference(mode):
    """The completed rep rushes through the stretch where the missed one stalls. Whichever is 'now',
    the difference is there and starts at about the same height."""
    for k in range(4):
        made, miss = noisy("made", 10 * k), noisy("miss", 10 * k + 1, stop_at=0.55)
        a = compare(miss, [made], request(miss, [made], mode, "success_vs_fail")).earliest
        b = compare(made, [miss], request(made, [miss], mode, "success_vs_fail")).earliest
        assert a is not None and b is not None
        assert abs(a.height - b.height) < 0.12
