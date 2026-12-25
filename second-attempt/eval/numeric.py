"""Level 1: simulated bar positions into the analysis. No pixels, so it isolates the maths from the tracking."""
from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
from second_attempt.analysis import analyse_set
from second_attempt.contracts import AnalyseRequest, Lift
from tests.analysis.simulate import simulate_set

from eval.metrics import Score

NOW = datetime(2026, 1, 1, tzinfo=UTC)
BASE = {"noise_px": 1.0, "fps": 30.0}
CONDITIONS: dict[str, dict] = {
    "baseline": {},
    "noise 0 px": {"noise_px": 0.0},
    "noise 2 px": {"noise_px": 2.0},
    "noise 4 px": {"noise_px": 4.0},
    "noise 8 px": {"noise_px": 8.0},
    "15 fps": {"fps": 15.0},
    "60 fps": {"fps": 60.0},
    "one 0.2 s gap": {"gap_s": 0.2},
    "one 0.5 s gap": {"gap_s": 0.5},
    "one 1.0 s gap": {"gap_s": 1.0},
    "walkout and rerack": {"walkout": True, "rerack": True},
    "camera drifts 20 px": {"camera_drift_px": 20.0},
}


def run(sets_per_lift: int, seed: int) -> dict[str, dict]:
    results = {}
    for row, (name, change) in enumerate(CONDITIONS.items()):
        score = Score()
        for lift in Lift:
            for k in range(sets_per_lift):
                options = {**BASE, **change}
                rng = np.random.default_rng([seed, row, list(Lift).index(lift), k])
                gap = options.pop("gap_s", None)
                options |= dict(
                    lift=lift, reps=int(rng.integers(1, 7)), fail_last=bool(rng.random() < 0.4),
                    first_velocity=float(rng.uniform(0.25, 0.6)), velocity_decay=float(rng.uniform(0.02, 0.14)),
                    dip=float(rng.uniform(0.3, 0.75)), dip_at=float(rng.uniform(0.35, 0.6)),
                    drift_m=float(rng.uniform(0.0, 0.05)), pause_s=float(rng.choice([0.0, 0.0, 0.6])),
                    seed=int(rng.integers(1 << 31)), pose=False, sigma_rel=0.02,
                    scale_error=float(rng.normal(0, 0.02)))
                tracked, truth = simulate_set(**options)
                if gap:                         # hide the bar at a random moment of a random rep
                    start, end = truth.reps[int(rng.integers(len(truth.reps)))].concentric
                    at = float(rng.uniform(start, end))
                    tracked, truth = simulate_set(**options, gaps=[(at - gap / 2, at + gap / 2)])
                score.add(analyse_set(AnalyseRequest(tracked=tracked), id="eval", now=NOW), truth)
        results[name] = score.summary()
    return results
