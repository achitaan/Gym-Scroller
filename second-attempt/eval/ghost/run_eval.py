#!/usr/bin/env python3
# ruff: noqa: E501 (report sentences)
"""Ghost Mode evaluation. Run from anywhere:

    python eval/ghost/run_eval.py --quick            # few seeds, few clips, a few minutes
    python eval/ghost/run_eval.py                    # full trajectory suites, all video conditions
    python eval/ghost/run_eval.py --suites kinematics,divergence

Writes results.json and REPORT.md next to this file. Synthetic and real results are never pooled. This script
only measures: it holds no threshold of the product and tunes nothing. A suite that crashes is reported as
crashed, not skipped silently. Suites that are not selected keep their previous result (marked with its time).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import tempfile
import time
import traceback
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "api"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from second_attempt.contracts import Lift, RepOutcome  # noqa: E402
from second_attempt.ghost.contracts import (  # noqa: E402
    OBSERVED,
    CompareRequest,
    ComparisonKind,
    RepRef,
    SyncMode,
)
from second_attempt.ghost.synth import Onset, make_rep, make_track  # noqa: E402

cv2.setNumThreads(2)
LIFTS = [Lift.squat, Lift.bench, Lift.deadlift]


# ---------- statistics ----------
def boot(values, stat=np.median, n=1000, seed=0, clusters=None) -> dict:
    """Point estimate and 95 % percentile bootstrap. clusters: resample whole trials, not frames."""
    v = np.asarray([np.nan if a is None else a for a in values], float)
    ok = np.isfinite(v)
    v = v[ok]
    if v.size == 0:
        return {"value": None, "lo": None, "hi": None, "n": 0}
    rng = np.random.default_rng(seed)
    if clusters is None:
        draws = [stat(v[rng.integers(0, v.size, v.size)]) for _ in range(n)] if v.size > 1 else [np.nan]
        k = v.size
    else:
        c = np.asarray(clusters)[ok]
        groups = [v[c == u] for u in np.unique(c)]
        k = len(groups)
        draws = (
            [stat(np.concatenate([groups[j] for j in rng.integers(0, k, k)])) for _ in range(min(n, 400))]
            if k > 1
            else [np.nan]
        )
    lo, hi = np.nanpercentile(draws, [2.5, 97.5]) if np.isfinite(draws).any() else (np.nan, np.nan)

    def f(a):
        return None if not np.isfinite(a) else round(float(a), 5)

    return {"value": f(stat(v)), "lo": f(lo), "hi": f(hi), "n": int(k)}


def p95(a):
    return np.percentile(a, 95)


def rms(a):
    return float(np.sqrt(np.mean(np.square(a))))


# ---------- helpers ----------
def slice_of(track, lift, rid, index=1):
    from second_attempt.ghost.motion import build_motion, segment
    from second_attempt.ghost.sync import RepSlice

    motion = build_motion(track)
    reps = segment(track, motion, lift)
    if len(reps) < index:
        raise LookupError("no rep found")
    return RepSlice(
        ref=RepRef(recording_id=rid, rep=index),
        label=rid,
        lift=lift,
        load_kg=100.0,
        track=track,
        motion=motion,
        rep=reps[index - 1],
    )


def run_compare(subject, refs, mode):
    from second_attempt.ghost.sync import compare

    return compare(
        subject,
        refs,
        CompareRequest(
            kind=ComparisonKind.vs_reference, mode=mode, subject=subject.ref, references=[r.ref for r in refs]
        ),
    )


def rand_params(rng, lift):
    return dict(
        load_ratio=float(rng.uniform(0.65, 0.95)),
        sticking_depth=float(rng.uniform(0.2, 0.7)),
        drift_m=float(rng.uniform(0.01, 0.05)),
        ecc_s=float(rng.uniform(1.0, 2.4)),
        pause_s=float(rng.choice([0.05, 0.3, 0.8])),
        con_s=float(rng.uniform(0.9, 2.6)),
        rom_m=float({Lift.bench: 0.36}.get(lift, 0.55) * rng.uniform(0.85, 1.15)),
    )


def rand_obs(rng):
    return dict(
        noise_px=float(rng.choice([0.3, 0.8, 1.5])),
        fps=float(rng.choice([30, 30, 60])),
        px_per_m=float(rng.uniform(220, 420)),
        vfr=bool(rng.random() < 0.3),
        dropout=0.01,
        pose=False,
        seed=int(rng.integers(1 << 30)),
    )


# ---------- video suites ----------
def track_metrics(track, truth) -> dict:
    """Per-frame errors plus event metrics for one synthetic clip."""
    n = min(len(track.frames), truth.t.size)
    fr = track.frames[:n]
    xy = np.array([[np.nan if f.x is None else f.x, np.nan if f.y is None else f.y] for f in fr], float)
    err = np.hypot(*(xy - truth.plate_px[:n]).T)
    dia = 2 * truth.radius_px[:n].max(1)
    obs = np.array([f.state in OBSERVED for f in fr])
    occ = truth.occluded[:n]
    wrong = obs & (err > 0.5 * dia)  # confident about something that is not the plate
    switches = int(np.sum(np.diff(np.concatenate([[0], wrong.astype(int)])) == 1))
    recov, missing = [], 0
    ends = np.where(occ[:-1] & ~occ[1:])[0] + 1
    for e in ends:
        good = np.where(obs[e:] & (err[e:] < 0.1 * dia[e:]))[0]
        if good.size:
            recov.append(float(truth.t[e + good[0]] - truth.t[e]))
        else:
            missing += 1
    vis = obs & ~occ
    off = xy - truth.plate_px[:n]  # a constant offset does not change velocity or path shape
    centred = np.hypot(*(off - np.nanmedian(off[vis], axis=0)).T) if vis.any() else err
    sig = np.array([np.nan if f.sigma_px is None else f.sigma_px for f in fr], float)
    return {
        "frames": n,
        "frame_count_error": len(track.frames) - truth.t.size,
        "err_px": err[vis].tolist(),
        "err_pct": (100 * err / dia)[vis].tolist(),
        "centred_pct": (100 * centred / dia)[vis].tolist(),
        "err_all_pct": (100 * err / dia)[np.isfinite(err)].tolist(),
        "coverage_visible": float(np.mean(obs[~occ])) if (~occ).any() else None,
        "claimed_seen_while_hidden": float(np.mean(obs[occ])) if occ.any() else None,
        "hidden_err_pct": (100 * err / dia)[occ & np.isfinite(err)].tolist(),
        "id_switches": switches,
        "recovery_s": recov,
        "not_recovered": missing,
        "z": (err / np.sqrt(2) / sig)[vis].tolist(),
        "ms_per_frame": track.runtime_ms_per_frame,
    }


def match_reps(pred, truth):
    """Greedy matching on concentric overlap (IoU >= 0.3). pred/truth: (start, end) lists."""
    pairs, used = [], set()
    for i, (a, b) in enumerate(truth):
        best, bi = 0.3, None
        for j, (c, d) in enumerate(pred):
            if j in used:
                continue
            iou = max(0, min(b, d) - max(a, c)) / max(max(b, d) - min(a, c), 1e-9)
            if iou >= best:
                best, bi = iou, j
        if bi is not None:
            used.add(bi)
            pairs.append((i, bi))
    return pairs


def velocity_metrics(track, truth) -> dict:
    from second_attempt.ghost.motion import build_motion

    m = build_motion(track)
    t = np.array(m.t)
    ok = np.array(m.observed)
    # against the plane velocity, at the raw timestamps the pipeline reports
    vt = np.interp(t, truth.t, truth.vy)
    scale = {"m": 1.0, "plate": 0.45}.get(m.scale.unit)
    if scale is None:
        return {"unit": m.scale.unit, "e": [], "z": [], "rel_peak": None}
    e = np.array(m.vy) * scale - vt
    s = np.array(m.sigma_v) * scale
    return {
        "unit": m.scale.unit,
        "e": e[ok].tolist(),
        "z": (e / np.maximum(s, 1e-9))[ok].tolist(),
        "rel_peak": float((np.max(np.array(m.vy)[ok]) * scale - vt[ok].max()) / vt[ok].max()),
    }


def video_conditions(quick: bool) -> list[tuple[str, dict, dict]]:
    base = [("base", {}, {})]
    sweep = [
        ("yaw 15", {"yaw_deg": 15}, {}),
        ("yaw 30", {"yaw_deg": 30}, {}),
        ("yaw 45", {"yaw_deg": 45}, {}),
        ("occlusion 0.25 s", {"occ": 0.25}, {}),
        ("occlusion 0.5 s", {"occ": 0.5}, {}),
        ("occlusion 1.0 s", {"occ": 1.0}, {}),
        ("shake 8 px", {"shake_px": 8}, {}),
        ("shake 20 px + pan 60 px", {"shake_px": 20, "pan_px": 60}, {}),
        ("noise x4", {"noise": 12.0}, {}),
        ("dark + noise", {"noise": 9.0, "brightness": 0.35}, {}),
        ("24 fps", {"fps": 24}, {}),
        ("60 fps", {"fps": 60}, {}),
        ("fast rep", {}, {"con_s": 0.7, "ecc_s": 0.8}),
        ("black plate", {"plate_kg": 45}, {}),
    ]
    if quick:
        keep = {
            "yaw 30",
            "yaw 45",
            "occlusion 0.5 s",
            "shake 20 px + pan 60 px",
            "dark + noise",
            "black plate",
        }
        sweep = [s for s in sweep if s[0] in keep]
    return base + sweep


def suite_video(a) -> dict:
    from second_attempt.ghost.motion import build_motion, segment
    from second_attempt.ghost.synth import render_video
    from second_attempt.ghost.vision import TrackOptions, track_video

    out = {}
    for name, rk, pk in video_conditions(a.quick):
        lifts = LIFTS if name == "base" or not a.quick else [Lift.squat]
        rows, vel, seg, failures = [], [], [], []
        for li, lift in enumerate(lifts):
            rep = make_rep(lift, **{"con_s": 1.3, "ecc_s": 1.3, "seed": li, **pk})
            kw = {"size": (480, 854), "fps": 30, "seed": li, **rk}
            occ = kw.pop("occ", None)
            if occ:  # hidden in the middle of the concentric
                mid = 0.6 + (rep.concentric.start_s + rep.concentric.end_s) / 2
                kw["occlusions"] = [(mid - occ / 2, mid + occ / 2)]
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "clip.mp4"
                truth = render_video(rep, p, **kw)
                try:
                    tr = track_video(p, lift=lift, options=TrackOptions(pose=False, detector=a.detector))
                except Exception as e:  # noqa: BLE001 - a crash is a result
                    failures.append(f"{lift}: {type(e).__name__}: {e}")
                    continue
            r = track_metrics(tr, truth)
            r["lift"], r["model"], r["yaw_est"] = str(lift), tr.bar_model, tr.perspective.yaw_deg
            r["corrected"] = tr.perspective.corrected
            rows.append(r)
            try:
                vel.append(velocity_metrics(tr, truth))
                m = build_motion(tr)
                reps = segment(tr, m, lift)
                g = truth.reps[0]
                pairs = match_reps(
                    [(q.concentric.start_s, q.concentric.end_s) for q in reps],
                    [(g.concentric.start_s, g.concentric.end_s)],
                )
                seg.append(
                    {
                        "n": len(reps),
                        "start_ms": 1000 * (reps[pairs[0][1]].concentric.start_s - g.concentric.start_s)
                        if pairs
                        else None,
                    }
                )
            except Exception as e:  # noqa: BLE001
                failures.append(f"{lift} motion: {type(e).__name__}: {e}")
        ids = [i for i, r in enumerate(rows) for _ in r["err_px"]]
        px = [x for r in rows for x in r["err_px"]]
        pc = [x for r in rows for x in r["err_pct"]]
        ve = [x for v in vel for x in v["e"]]
        out[name] = {
            "clips": len(rows),
            "median_px": boot(px, clusters=ids),
            "p95_px": boot(px, p95, clusters=ids),
            "median_pct": boot(pc, clusters=ids),
            "p95_pct": boot(pc, p95, clusters=ids),
            "centred_pct": boot([x for r in rows for x in r["centred_pct"]], clusters=ids),
            "coverage": boot([r["coverage_visible"] for r in rows], np.mean),
            "id_switches": sum(r["id_switches"] for r in rows),
            "recovery_s": [round(x, 3) for r in rows for x in r["recovery_s"]],
            "not_recovered": sum(r["not_recovered"] for r in rows),
            "claimed_seen_while_hidden": boot([r["claimed_seen_while_hidden"] for r in rows], np.mean),
            "hidden_err_pct": boot([x for r in rows for x in r["hidden_err_pct"]]),
            "sigma_within_1": round(float(np.mean(np.abs([z for r in rows for z in r["z"]]) < 1)), 3)
            if px
            else None,
            "velocity_rmse": round(rms(ve), 4) if ve else None,
            "velocity_bias": round(float(np.mean(ve)), 4) if ve else None,
            "units": sorted({v["unit"] for v in vel}),
            "rep_count": [s["n"] for s in seg],
            "concentric_start_ms": [None if s["start_ms"] is None else round(s["start_ms"], 1) for s in seg],
            "yaw_est": [r["yaw_est"] for r in rows],
            "perspective_corrected": [r["corrected"] for r in rows],
            "ms_per_frame": boot([r["ms_per_frame"] for r in rows], np.mean),
            "model": sorted({r["model"] for r in rows}),
            "failures": failures,
        }
        print(
            f"  video {name}: median {out[name]['median_pct']['value']} % of diameter, "
            f"coverage {out[name]['coverage']['value']}, switches {out[name]['id_switches']} {failures}",
            flush=True,
        )
    return out


def suite_real(a) -> dict:
    """AI-annotated public clips. The footage is not in the repository, see fetch_clips.py."""
    from second_attempt.ghost.motion import build_motion, segment
    from second_attempt.ghost.vision import TrackOptions, track_video

    root = a.data / "clips"
    clips, missing = {}, []
    for f in sorted((HERE / "annotations").glob("*.json")):
        ann = json.loads(f.read_text())
        p = root / ann["file"]
        if not p.exists():
            missing.append(ann["clip"])
            continue
        lift = Lift(ann["lift"])
        try:
            tr = track_video(p, lift=lift, options=TrackOptions(pose=False, detector=a.detector))
            m = build_motion(tr)
            reps = segment(tr, m, lift)
        except Exception as e:  # noqa: BLE001
            clips[ann["clip"]] = {"crash": f"{type(e).__name__}: {e}"}
            print(f"  real {ann['clip']}: CRASH {e}", flush=True)
            continue
        by = {fr.i: fr for fr in tr.frames}
        px, pc, vec, seen, wrong, unseen = [], [], [], 0, 0, 0
        for q in ann["frames"]:
            if q["x"] is None:
                continue
            fr = by.get(q["i"])
            if fr is None or fr.x is None:
                unseen += 1
                continue
            d = q["rx"] + q["ry"]
            e = math.hypot(fr.x - q["x"], fr.y - q["y"])
            px.append(e)
            pc.append(100 * e / d)
            vec.append((100 * (fr.x - q["x"]) / d, 100 * (fr.y - q["y"]) / d))
            if fr.state in OBSERVED:
                seen += 1
                wrong += e > 0.5 * d
        ts = [f.t for f in tr.frames]

        def at(i, ts=ts):
            return None if i is None else ts[min(i, len(ts) - 1)]

        gt = [(at(r["concentric_start_i"]), at(r["concentric_end_i"])) for r in ann["reps"]]
        pr = [(r.concentric.start_s, r.concentric.end_s) for r in reps]
        pairs = match_reps(pr, gt)
        clips[ann["clip"]] = {
            "lift": str(lift),
            "n_annotated": len(ann["frames"]),
            "err_px": [round(x, 2) for x in px],
            "err_pct": [round(x, 2) for x in pc],
            "median_px": round(float(np.median(px)), 2) if px else None,
            "median_pct": round(float(np.median(pc)), 2) if pc else None,
            "p95_pct": round(float(p95(pc)), 2) if pc else None,
            "offset_pct": [round(float(z), 2) for z in np.median(vec, axis=0)] if vec else None,
            "centred_pct": round(float(np.median(np.hypot(*(np.array(vec) - np.median(vec, axis=0)).T))), 2)
            if vec
            else None,
            "no_position": unseen,
            "observed": seen,
            "confidently_wrong": int(wrong),
            "coverage": round(tr.coverage, 3),
            "unit": m.scale.unit,
            "reps_true": len(gt),
            "reps_found": len(pr),
            "matched": len(pairs),
            "start_ms": [round(1000 * (pr[j][0] - gt[i][0]), 1) for i, j in pairs],
            "end_ms": [round(1000 * (pr[j][1] - gt[i][1]), 1) for i, j in pairs],
            "outcomes": [[ann["reps"][i]["outcome"], str(reps[j].outcome.value)] for i, j in pairs],
            "review_spans": len(tr.review),
            "issues": [q.code for q in tr.issues],
            "ms_per_frame": tr.runtime_ms_per_frame,
            "model": tr.bar_model,
        }
        c = clips[ann["clip"]]
        print(
            f"  real {ann['clip']}: median {c['median_pct']} %, p95 {c['p95_pct']} %, wrong {wrong}, "
            f"reps {len(pr)}/{len(gt)}, start {c['start_ms']}",
            flush=True,
        )
    good = {k: v for k, v in clips.items() if "crash" not in v}
    ids = [k for k, v in good.items() for _ in v["err_pct"]]
    pct = [x for v in good.values() for x in v["err_pct"]]
    oc = [p for v in good.values() for p in v["outcomes"]]
    return {
        "clips": clips,
        "missing_clips": missing,
        "summary": {
            "median_pct": boot(pct, clusters=ids),
            "p95_pct": boot(pct, p95, clusters=ids),
            "within_5pct": boot([x < 5 for x in pct], np.mean, clusters=ids),
            "rep_count_exact": boot([v["reps_true"] == v["reps_found"] for v in good.values()], np.mean),
            "start_mae_ms": boot([abs(x) for v in good.values() for x in v["start_ms"]], np.mean),
            "end_mae_ms": boot([abs(x) for v in good.values() for x in v["end_ms"]], np.mean),
            "outcome_accuracy": boot([x == y for x, y in oc], np.mean),
        },
    }


# ---------- trajectory suites ----------
def suite_kinematics(a) -> dict:
    n = 10 if a.quick else 40
    out = {}
    for cond, kw in {
        "noise 0.3 px": {"noise_px": 0.3},
        "noise 1 px": {"noise_px": 1.0},
        "noise 2 px": {"noise_px": 2.0},
        "1 px, 60 fps": {"noise_px": 1.0, "fps": 60},
        "1 px, vfr": {"noise_px": 1.0, "vfr": True},
        "1 px, 0.4 s occlusion": {"noise_px": 1.0, "occ": True},
    }.items():
        e_, z_, za, pk, ids, rs = [], [], [], [], [], []
        for lift in LIFTS:
            for s in range(n):
                rng = np.random.default_rng(1000 + s)
                rep = make_rep(lift, seed=s, **rand_params(rng, lift))
                k = dict(kw)
                if k.pop("occ", False):
                    c = 0.6 + (rep.concentric.start_s + rep.concentric.end_s) / 2
                    k["occlusions"] = [(c - 0.2, c + 0.2)]
                tr, truth = make_track(rep, pose=False, seed=s, **k)
                r = velocity_metrics(tr, truth)
                key = f"{lift}{s}"
                e_ += r["e"]
                z_ += r["z"]
                ids += [key] * len(r["e"])
                pk.append(100 * r["rel_peak"])
                rs.append(rms(r["e"]))
                za.append(np.std(r["z"]))
        z = np.array(z_)
        out[cond] = {
            "rmse_mps": boot(e_, rms, clusters=ids),
            "bias_mps": boot(e_, np.mean, clusters=ids),
            "peak_velocity_bias_pct": boot(pk, np.mean),
            "within_1_sigma": boot(np.abs(z) < 1, np.mean, clusters=ids),
            "within_2_sigma": boot(np.abs(z) < 2, np.mean, clusters=ids),
        }
    return out


def suite_segmentation(a) -> dict:
    from second_attempt.ghost.motion import build_motion, segment

    n = 25 if a.quick else 120
    out = {}
    for lift in LIFTS:
        exact, tp, fp, fn, st, en, oc, ms = [], 0, 0, 0, [], [], [], []
        for s in range(n):
            rng = np.random.default_rng(5000 + s)
            k = int(rng.integers(1, 4))
            fail = rng.random() < 0.35
            p = rand_params(rng, lift)
            reps = [
                make_rep(
                    lift,
                    seed=10 * s + j,
                    fail=fail and j == k - 1,
                    **{**p, "con_s": p["con_s"] * (1 + 0.12 * j)},
                )
                for j in range(k)
            ]
            tr, truth = make_track(reps, gap_s=float(rng.uniform(0.3, 1.2)), **rand_obs(rng))
            t0 = time.perf_counter()
            got = segment(tr, build_motion(tr), lift)
            ms.append(1000 * (time.perf_counter() - t0))
            gt = [(r.concentric.start_s, r.concentric.end_s) for r in truth.reps]
            pr = [(r.concentric.start_s, r.concentric.end_s) for r in got]
            pairs = match_reps(pr, gt)
            exact.append(len(gt) == len(pr))
            tp += len(pairs)
            fp += len(pr) - len(pairs)
            fn += len(gt) - len(pairs)
            for i, j in pairs:
                st.append(1000 * (pr[j][0] - gt[i][0]))
                en.append(1000 * (pr[j][1] - gt[i][1]))
                oc.append((truth.reps[i].outcome, got[j].outcome))
        fails = [b for g, b in oc if g is RepOutcome.failed]
        comp = [b for g, b in oc if g is RepOutcome.completed]
        out[str(lift.value)] = {
            "sets": n,
            "count_exact": boot(exact, np.mean),
            "precision": round(tp / max(tp + fp, 1), 4),
            "recall": round(tp / max(tp + fn, 1), 4),
            "f1": round(2 * tp / max(2 * tp + fp + fn, 1), 4),
            "start_mae_ms": boot(np.abs(st), np.mean),
            "start_bias_ms": boot(st, np.mean),
            "end_mae_ms": boot(np.abs(en), np.mean),
            "end_bias_ms": boot(en, np.mean),
            "failed_recognised": boot([b is RepOutcome.failed for b in fails], np.mean),
            "failed_called_completed": boot([b is RepOutcome.completed for b in fails], np.mean),
            "completed_recognised": boot([b is RepOutcome.completed for b in comp], np.mean),
            "ms_per_set": boot(ms, np.mean),
        }
    return out


def suite_sync(a) -> dict:
    n = 8 if a.quick else 40
    out = {}
    for lift in LIFTS:
        start, pos, dtw, ms, bad = [], [], [], defaultdict(list), []
        ids = []
        for s in range(n):
            rng = np.random.default_rng(9000 + s)
            p = rand_params(rng, lift)
            q = dict(
                p,
                con_s=p["con_s"] * float(rng.uniform(0.7, 1.4)),
                ecc_s=p["ecc_s"] * float(rng.uniform(0.7, 1.4)),
                pause_s=float(rng.uniform(0.1, 0.8)),
            )
            o = rand_obs(rng)
            ta, tha = make_track(make_rep(lift, seed=s, **p), **o)
            tb, thb = make_track(make_rep(lift, seed=s, **q), **dict(o, seed=o["seed"] + 1), lead_s=1.1)
            ra, rb = tha.reps[0], thb.reps[0]
            try:
                A, B = slice_of(ta, lift, "a"), slice_of(tb, lift, "b")
                start.append(
                    1000
                    * (
                        (A.rep.concentric.start_s - ra.concentric.start_s)
                        - (B.rep.concentric.start_s - rb.concentric.start_s)
                    )
                )
                u = np.linspace(0.08, 0.92, 29)
                sa = ra.concentric.start_s + u * (ra.concentric.end_s - ra.concentric.start_s)
                # same profile stretched in time: equal phase = equal fraction of the duration = equal height
                want = rb.concentric.start_s + u * (rb.concentric.end_s - rb.concentric.start_s)
                for mode, sink in ((SyncMode.position, pos), (SyncMode.phase, dtw)):
                    t0 = time.perf_counter()
                    c = run_compare(A, [B], mode)
                    ms[mode.value].append(1000 * (time.perf_counter() - t0))
                    m = c.maps[0]
                    got = np.interp(sa, m.s_t, m.r_t)
                    sink += (1000 * np.abs(got - want)).tolist()
                ids += [s] * u.size
                t0 = time.perf_counter()
                run_compare(A, [B], SyncMode.real_time)
                ms["real_time"].append(1000 * (time.perf_counter() - t0))
            except Exception as e:  # noqa: BLE001
                bad.append(f"seed {s}: {type(e).__name__}: {e}")
        good_pos = ids[: len(pos)]
        out[str(lift.value)] = {
            "pairs": n,
            "relative_start_error_ms": boot(np.abs(start), np.mean),
            "relative_start_p95_ms": boot(np.abs(start), p95),
            "position_time_error_ms": boot(pos, np.median, clusters=good_pos),
            "position_time_p95_ms": boot(pos, p95, clusters=good_pos),
            "phase_time_error_ms": boot(dtw, np.median, clusters=ids[: len(dtw)]),
            "phase_time_p95_ms": boot(dtw, p95, clusters=ids[: len(dtw)]),
            "compare_ms": {k: boot(v, np.mean) for k, v in ms.items()},
            "errors": bad,
        }
    return out


def suite_divergence(a) -> dict:
    """Same rep, new camera noise, one injected change. Early alarm = onset reported > 0.1 s too soon."""
    n = 6 if a.quick else 25
    mags = {"velocity": [-0.05, -0.10, -0.20, -0.30], "horizontal": [0.01, 0.02, 0.04, 0.08]}
    out = {}
    for mode in (SyncMode.real_time, SyncMode.position):
        cells = {}
        null, drifted = [], []
        for lift in LIFTS:
            for s in range(n):
                rng = np.random.default_rng(20000 + s)
                p = rand_params(rng, lift)
                o = {**rand_obs(rng), "noise_px": float(rng.choice([0.3, 0.8]))}
                ref, _ = make_track(make_rep(lift, seed=s, **p), **o)
                try:
                    R = slice_of(ref, lift, "ref")
                except LookupError:
                    continue

                def go(rep, k, R=R, o=o, lift=lift, mode=mode):
                    tr, th = make_track(rep, **{**o, "seed": o["seed"] + k})
                    try:
                        return run_compare(slice_of(tr, lift, "sub"), [R], mode), th
                    except LookupError:
                        return None, th

                c, _ = go(make_rep(lift, seed=s, **p), 1)
                null.append(None if c is None else c.earliest is not None)
                q = dict(
                    p,
                    con_s=p["con_s"] * float(rng.uniform(0.97, 1.03)),
                    drift_m=p["drift_m"] + float(rng.uniform(-0.004, 0.004)),
                )
                c, _ = go(make_rep(lift, seed=s, **q), 2)
                drifted.append(None if c is None else c.earliest is not None)
                for ch, ms_ in mags.items():
                    for j, mag in enumerate(ms_):
                        rep = make_rep(
                            lift,
                            seed=s,
                            onset=Onset(height=float(rng.uniform(0.25, 0.6)), channel=ch, magnitude=mag),
                            **p,
                        )
                        c, th = go(rep, 3 + j)
                        cell = cells.setdefault(
                            f"{ch} {mag:+.2f}", {"err": [], "hit": [], "early": [], "right_channel": []}
                        )
                        ev = None if c is None else c.earliest
                        if ev is None:
                            cell["hit"].append(0)
                            continue
                        d = ev.subject_s - th.reps[0].onset_s
                        cell["early"].append(d < -0.1)
                        cell["hit"].append(int(d >= -0.1))
                        if d >= -0.1:
                            cell["err"].append(1000 * d)
                            name = str(ev.channel.value)
                            cell["right_channel"].append((name == "horizontal") == (ch == "horizontal"))
        out[mode.value] = {
            "false_alarm_identical": boot(null, np.mean),
            "alarm_small_natural_variation": boot(drifted, np.mean),
            "cells": {
                k: {
                    "detected": boot(v["hit"], np.mean),
                    "missed": round(1 - float(np.mean(v["hit"])), 3),
                    "early_alarm_rate": round(sum(v["early"]) / max(len(v["hit"]), 1), 3),
                    "onset_delay_ms": boot(v["err"]),
                    "onset_abs_p95_ms": boot(np.abs(v["err"]), p95),
                    "right_channel": boot(v["right_channel"], np.mean),
                }
                for k, v in cells.items()
            },
        }
        print(
            f"  divergence {mode.value}: false alarm {out[mode.value]['false_alarm_identical']}", flush=True
        )
    return out


# ---------- report ----------
def ci(b, d=2, unit=""):
    if b is None or b.get("value") is None:
        return "n/a"
    if b["lo"] is None:
        return f"{b['value']:.{d}f}{unit}"
    return f"{b['value']:.{d}f}{unit} [{b['lo']:.{d}f}, {b['hi']:.{d}f}]"


def pct(b):
    return (
        ci({k: (v * 100 if k != "n" and v is not None else v) for k, v in b.items()}, 0, " %") if b else "n/a"
    )


def table(head, rows):
    return (
        ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        + ["| " + " | ".join("n/a" if c is None else str(c) for c in r) + " |" for r in rows]
        + [""]
    )


def problems(R) -> list[str]:
    """Plain list of what is not good enough. Reporting limits only, nothing in the product reads these."""
    out = []
    for name, s in R["suites"].items():
        if "crash" in s:
            out.append(f"Suite **{name}** crashed: `{s['crash'].splitlines()[-1]}`")
    ok = {k: v.get("data") for k, v in R["suites"].items() if "data" in v}
    for k, v in (ok.get("video") or {}).items():
        if v["failures"]:
            out.append(f"Synthetic video, {k}: {'; '.join(v['failures'])}")
        if v["id_switches"]:
            out.append(f"Synthetic video, {k}: on something other than the plate {v['id_switches']} time(s).")
        if (v["p95_pct"]["value"] or 0) > 5:
            out.append(
                f"Synthetic video, {k}: p95 centre error {v['p95_pct']['value']:.1f} % of the plate diameter."
            )
        if any(c != 1 for c in v["rep_count"]):
            out.append(f"Synthetic video, {k}: rep count {v['rep_count']} where every clip has exactly 1.")
        if v["not_recovered"]:
            out.append(
                f"Synthetic video, {k}: never recovered the plate after {v['not_recovered']} occlusion(s)."
            )
    for k, v in ((ok.get("real") or {}).get("clips") or {}).items():
        if "crash" in v:
            out.append(f"Real, {k}: crashed, {v['crash']}")
            continue
        if v["confidently_wrong"]:
            out.append(
                f"Real, {k}: {v['confidently_wrong']} of {v['observed']} annotated frames are confidently "
                "on the wrong object (more than half a diameter off)."
            )
        if v["reps_true"] != v["reps_found"]:
            out.append(f"Real, {k}: found {v['reps_found']} rep(s), annotation has {v['reps_true']}.")
        if any(x != y for x, y in v["outcomes"]):
            out.append(f"Real, {k}: outcome (annotated, found) = {v['outcomes']}.")
        if (v["p95_pct"] or 0) > 10 and not v["confidently_wrong"]:
            out.append(f"Real, {k}: p95 centre error {v['p95_pct']} % of the diameter.")
    for k, v in (ok.get("kinematics") or {}).items():
        w = v["within_1_sigma"]["value"]
        if w is not None and not 0.55 < w < 0.85:
            out.append(
                f"Velocity sigma, {k}: {100 * w:.0f} % of errors inside 1 sigma (68 % expected), "
                + ("overconfident." if w < 0.68 else "too cautious.")
            )
    for k, v in (ok.get("segmentation") or {}).items():
        if (v["count_exact"]["value"] or 0) < 0.95:
            out.append(f"Segmentation, {k}: exact rep count in only {pct(v['count_exact'])} of sets.")
        f = v["failed_called_completed"]["value"]
        if f:
            out.append(f"Segmentation, {k}: {100 * f:.0f} % of failed reps are called completed.")
    for k, v in (ok.get("sync") or {}).items():
        if v["errors"]:
            out.append(
                f"Sync, {k}: {len(v['errors'])} of {v['pairs']} pairs could not be compared, "
                f"first: {v['errors'][0]}"
            )
    for k, v in (ok.get("divergence") or {}).items():
        if v["false_alarm_identical"]["value"]:
            out.append(
                f"Divergence, {k}: {pct(v['false_alarm_identical'])} false alarms on two recordings of the "
                "same rep."
            )
        for c, w in v["cells"].items():
            if w["missed"] > 0.5:
                out.append(f"Divergence, {k}, {c}: misses {100 * w['missed']:.0f} %.")
            if w["early_alarm_rate"] > 0.1:
                out.append(
                    f"Divergence, {k}, {c}: {100 * w['early_alarm_rate']:.0f} % report an onset more than "
                    "0.1 s before the change exists."
                )
    return out


def report(R) -> str:
    S = R["suites"]
    L = [
        "# Ghost Mode evaluation",
        "",
        f"Generated {R['generated']} on {R['machine']} ({R['mode']}). Written by `run_eval.py`.",
        "",
        "Brackets are 95 % bootstrap intervals (whole clips or trials are resampled, not frames). With few "
        "clips they are rough. Synthetic results show what the code does under known conditions. They do not "
        "show how it does in a gym: that is the real section, which is small.",
        "",
        "## What is not good enough",
        "",
    ]
    pr = problems(R)
    L += [f"- {p}" for p in pr] or ["- Nothing crossed the reporting limits in the suites that ran."]
    L.append("")

    def data(name, title):
        L.extend([f"## {title}", ""])
        s = S.get(name)
        if s is None:
            L.extend(["Not run.", ""])
            return None
        if "crash" in s:
            L.extend(["Crashed:", "", "```", s["crash"][-1500:], "```", ""])
            return None
        L.extend(
            [
                f"Started {s['at']}, took {s['seconds']:.0f} s, {s['mode']} run. Load average on {os.cpu_count()} "
                f"cores: {s.get('load_start')} at the start, {s.get('load_end')} at the end. Above "
                f"{os.cpu_count()}, other jobs were competing and the runtimes are too high.",
                "",
            ]
        )
        return s["data"]

    if d := data("real", "Real footage"):
        L += [
            "Reference positions and rep boundaries were made by an AI looking at enlarged frames one by one, "
            "without seeing tracker output. **No human has checked them.** On repeated frames the annotation "
            "differs from itself by 1.5 to 2.2 px (median, about 1 to 1.5 % of the diameter), so errors "
            "below that cannot be told apart. Boundaries are good to about 2 frames (67 ms). "
            "There is no real bench press: no public side-view clip with a visible plate was found.",
            "",
        ]
        L += table(
            [
                "clip",
                "lift",
                "frames",
                "median error, % diameter",
                "p95",
                "constant offset x, y %",
                "median without it",
                "on wrong object",
                "coverage",
                "reps found / annotated",
                "start error ms",
                "end error ms",
                "outcome annotated > found",
            ],
            [
                [
                    k,
                    v["lift"],
                    v["n_annotated"],
                    v["median_pct"],
                    v["p95_pct"],
                    v["offset_pct"],
                    v["centred_pct"],
                    v["confidently_wrong"],
                    v["coverage"],
                    f"{v['reps_found']} / {v['reps_true']}",
                    v["start_ms"],
                    v["end_ms"],
                    ", ".join(f"{x} > {y}" for x, y in v["outcomes"]),
                ]
                if "crash" not in v
                else [k, "crash"] + ["-"] * 11
                for k, v in d["clips"].items()
            ],
        )
        s = d["summary"]
        L += [
            f"All clips: median error {ci(s['median_pct'])} % of the diameter, p95 {ci(s['p95_pct'])} %, "
            f"{pct(s['within_5pct'])} of frames within 5 %. Exact rep count {pct(s['rep_count_exact'])}. "
            f"Concentric start MAE {ci(s['start_mae_ms'], 0)} ms, end MAE {ci(s['end_mae_ms'], 0)} ms. "
            f"Outcome accuracy {pct(s['outcome_accuracy'])} (n = {s['outcome_accuracy']['n']}).",
            "",
        ]
        if d["missing_clips"]:
            L += [
                f"Not on this machine, so not evaluated: {', '.join(d['missing_clips'])}. "
                "Run `fetch_clips.py`.",
                "",
            ]
    if d := data("video", "Synthetic video: tracking"):
        L += ["Rendered clips with exact truth, one rep each. Clean graphics are easier than a gym.", ""]
        L += table(
            [
                "condition",
                "clips",
                "median px",
                "median % diameter",
                "p95 %",
                "median % without constant offset",
                "coverage",
                "wrong object",
                "recovery s",
                "seen while hidden",
                "velocity RMSE m/s",
                "bias m/s",
                "start error ms",
                "ms/frame",
            ],
            [
                [
                    k,
                    v["clips"],
                    ci(v["median_px"]),
                    ci(v["median_pct"]),
                    ci(v["p95_pct"]),
                    ci(v["centred_pct"]),
                    pct(v["coverage"]),
                    v["id_switches"],
                    v["recovery_s"] or "-",
                    pct(v["claimed_seen_while_hidden"]),
                    f"{v['velocity_rmse']} ({'/'.join(v['units'])})",
                    v["velocity_bias"],
                    v["concentric_start_ms"],
                    ci(v["ms_per_frame"], 0),
                ]
                for k, v in d.items()
            ],
        )
        L += ["Bar model used: " + ", ".join(sorted({m for v in d.values() for m in v["model"]})) + ".", ""]
    if d := data("kinematics", "Synthetic trajectories: velocity"):
        L += table(
            [
                "condition",
                "RMSE m/s",
                "bias m/s",
                "peak velocity bias %",
                "inside 1 sigma (ideal 68 %)",
                "inside 2 sigma (ideal 95 %)",
            ],
            [
                [
                    k,
                    ci(v["rmse_mps"], 4),
                    ci(v["bias_mps"], 4),
                    ci(v["peak_velocity_bias_pct"], 1),
                    pct(v["within_1_sigma"]),
                    pct(v["within_2_sigma"]),
                ]
                for k, v in d.items()
            ],
        )
    if d := data("segmentation", "Synthetic trajectories: reps"):
        L += ["Sets of 1 to 3 reps, 35 % end in a failure. No walk-outs or re-racks are simulated.", ""]
        L += table(
            [
                "lift",
                "sets",
                "exact count",
                "precision",
                "recall",
                "F1",
                "start MAE ms",
                "start bias ms",
                "end MAE ms",
                "failed found",
                "failed called completed",
                "completed found",
            ],
            [
                [
                    k,
                    v["sets"],
                    pct(v["count_exact"]),
                    v["precision"],
                    v["recall"],
                    v["f1"],
                    ci(v["start_mae_ms"], 0),
                    ci(v["start_bias_ms"], 0),
                    ci(v["end_mae_ms"], 0),
                    pct(v["failed_recognised"]),
                    pct(v["failed_called_completed"]),
                    pct(v["completed_recognised"]),
                ]
                for k, v in d.items()
            ],
        )
    if d := data("sync", "Synthetic trajectories: synchronisation"):
        L += [
            "Two reps with the same velocity profile, stretched by 0.7 to 1.4 in time, so the match for "
            "every moment is known.",
            "",
        ]
        L += table(
            [
                "lift",
                "pairs",
                "start mismatch ms (mean)",
                "p95",
                "position mode ms (median)",
                "p95",
                "phase mode ms (median)",
                "p95",
                "compare ms real / position / phase",
                "errors",
            ],
            [
                [
                    k,
                    v["pairs"],
                    ci(v["relative_start_error_ms"], 0),
                    ci(v["relative_start_p95_ms"], 0),
                    ci(v["position_time_error_ms"], 0),
                    ci(v["position_time_p95_ms"], 0),
                    ci(v["phase_time_error_ms"], 0),
                    ci(v["phase_time_p95_ms"], 0),
                    " / ".join(
                        ci({**v["compare_ms"].get(m, {"value": None}), "lo": None}, 0)
                        for m in ("real_time", "position", "phase")
                    ),
                    len(v["errors"]),
                ]
                for k, v in d.items()
            ],
        )
    if d := data("divergence", "Synthetic trajectories: where two reps start to differ"):
        L += [
            "The change starts at zero size and needs 0.12 to 0.24 s to grow, so some delay is certain. An onset "
            "reported more than 0.1 s before the change exists counts as an early alarm, not as a detection.",
            "",
        ]
        for mode, v in d.items():
            L += [
                f"### {mode}",
                "",
                f"Alarm on two recordings of the same rep: {pct(v['false_alarm_identical'])}. "
                f"Alarm on a rep that differs by at most 3 % in duration and 4 mm in drift: "
                f"{pct(v['alarm_small_natural_variation'])}.",
                "",
            ]
            L += table(
                [
                    "injected change (m/s or m)",
                    "detected",
                    "early alarm",
                    "delay ms (median)",
                    "p95 ms",
                    "right channel",
                ],
                [
                    [
                        k,
                        pct(c["detected"]),
                        f"{100 * c['early_alarm_rate']:.0f} %",
                        ci(c["onset_delay_ms"], 0),
                        ci(c["onset_abs_p95_ms"], 0),
                        pct(c["right_channel"]),
                    ]
                    for k, c in v["cells"].items()
                ],
            )
    L += [
        "## Known limits",
        "",
        "- Reported by the author of the motion module, not measured by this script: a 0.25 s pause is often not "
        "reported (found in 12 of 15 cases at 0.5 px noise, 5 of 15 at 1 px); peak speed reads up to 8 % low at "
        "3 px noise; a lone deadlift that fails near the top is called uncertain.",
        "- The tracker follows the outline of the whole plate stack. From an angle, that is a constant offset from "
        "the centre of the front face. It does not change velocity or path shape, so both errors are listed.",
        "- The synthetic drive starts abruptly (speed grows like time to the power 0.6 to 0.85). Real starts are "
        "softer, so the boundary errors of the two sections are not interchangeable.",
        "- Real clips: 9, from 5 sources, mostly squats and deadlifts by a few lifters. One failed rep.",
        "- Joint angles and pose are not evaluated: there is no pose truth for the real clips.",
        "",
        "## Rules",
        "",
        "- No threshold is tuned by this script. If one is changed because of the real clips, "
        "those clips are no longer a test set and this report has to say so.",
        "- Real footage is not in the repository. `fetch_clips.py` rebuilds it from pinned commits.",
        "- `annotate.html` lets a person check or replace the annotations. It writes the same format.",
        "",
    ]
    return "\n".join(L)


SUITES = {
    "kinematics": suite_kinematics,
    "segmentation": suite_segmentation,
    "sync": suite_sync,
    "divergence": suite_divergence,
    "video": suite_video,
    "real": suite_real,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--suites", default=",".join(SUITES))
    ap.add_argument("--detector", default="auto", choices=["auto", "rfdetr", "classical"])
    ap.add_argument(
        "--data", type=Path, default=Path(os.environ.get("GHOST_EVAL_DATA", Path.home() / "ghost-eval-data"))
    )
    ap.add_argument("--out", type=Path, default=HERE)
    a = ap.parse_args()
    if not a.data.exists() and Path("/home/user/ghost-eval-data").exists():
        a.data = Path("/home/user/ghost-eval-data")
    f = a.out / "results.json"
    R = json.loads(f.read_text()) if f.exists() else {"suites": {}}
    mode = ("quick" if a.quick else "full") + ("" if a.detector == "auto" else f", {a.detector} detector")
    for name in a.suites.split(","):
        print(f"[{name}]", flush=True)
        t0 = time.time()
        s = {
            "mode": mode,
            "at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
            "load_start": round(os.getloadavg()[0], 1),
        }
        try:
            s["data"] = SUITES[name](a)
        except Exception:  # noqa: BLE001 - reported, never hidden
            s["crash"] = traceback.format_exc()
            print(s["crash"], flush=True)
        s["seconds"] = round(time.time() - t0, 1)
        s["load_end"] = round(os.getloadavg()[0], 1)
        R["suites"][name] = s
        R.update(
            generated=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
            mode=mode,
            machine=f"{platform.machine()}, {os.cpu_count()} cores, Python {platform.python_version()}",
        )
        a.out.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(R, indent=1) + "\n")
        (a.out / "REPORT.md").write_text(report(R))
    print("\n".join(problems(R)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
