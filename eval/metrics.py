"""Scoring of an analysis against ground truth. Knows nothing about how either was produced."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import numpy as np
from second_attempt.contracts import SetAnalysis
from tests.analysis.simulate import TrueRep, Truth


@dataclass
class Score:
    """Accumulates over sets. A rep the analysis missed or invented is counted, never dropped silently."""

    sets: int = 0
    sets_with_right_count: int = 0
    true_reps: int = 0
    found_reps: int = 0
    invented_reps: int = 0
    outcomes: Counter = field(default_factory=Counter)
    velocity_error: list[float] = field(default_factory=list)
    velocity_sigma: list[float] = field(default_factory=list)
    velocity_missing: int = 0
    rom_error: list[float] = field(default_factory=list)
    rom_sigma: list[float] = field(default_factory=list)
    sticking_error: list[float] = field(default_factory=list)
    sticking_sigma: list[float] = field(default_factory=list)
    sticking_missing: int = 0
    sticking_true: int = 0

    def add(self, analysis: SetAnalysis, truth: Truth) -> None:
        self.sets += 1
        self.true_reps += len(truth.reps)
        self.sets_with_right_count += len(analysis.reps) == len(truth.reps)
        unmatched = list(analysis.reps)
        for true in truth.reps:
            rep = max(unmatched, key=lambda r: _overlap(r.concentric, true), default=None)
            if rep is None or _overlap(rep.concentric, true) <= 0:
                self.outcomes[true.outcome, "not found"] += 1
                continue
            unmatched.remove(rep)
            self.found_reps += 1
            self.outcomes[true.outcome, rep.outcome.value] += 1
            if rep.mean_velocity.value is None:
                self.velocity_missing += 1
            else:
                self.velocity_error.append(rep.mean_velocity.value - true.mean_velocity)
                self.velocity_sigma.append(rep.mean_velocity.sigma or 0.0)
            if rep.rom.value is not None:
                self.rom_error.append(rep.rom.value - true.rom_m)
                self.rom_sigma.append(rep.rom.sigma or 0.0)
            if true.sticking_height_pct is not None:
                self.sticking_true += 1
                if rep.sticking_height.value is None:
                    self.sticking_missing += 1
                else:
                    self.sticking_error.append(rep.sticking_height.value - true.sticking_height_pct)
                    self.sticking_sigma.append(rep.sticking_height.sigma or 0.0)
        self.invented_reps += len(unmatched)

    def summary(self) -> dict:
        failed = sum(n for (true, _), n in self.outcomes.items() if true == "failed")
        completed = sum(n for (true, _), n in self.outcomes.items() if true == "completed")
        return {
            "sets": self.sets,
            "true_reps": self.true_reps,
            "rep_count_exact": _ratio(self.sets_with_right_count, self.sets),
            "reps_found": _ratio(self.found_reps, self.true_reps),
            "reps_invented": self.invented_reps,
            "outcomes": {f"{t} -> {p}": n for (t, p), n in sorted(self.outcomes.items())},
            "misses_called_failed": _ratio(self.outcomes["failed", "failed"], failed),
            "makes_called_failed": _ratio(self.outcomes["completed", "failed"], completed),
            "mean_velocity": _errors(self.velocity_error, self.velocity_sigma),
            "mean_velocity_not_reported": self.velocity_missing,
            "rom": _errors(self.rom_error, self.rom_sigma),
            "sticking_height": _errors(self.sticking_error, self.sticking_sigma),
            "sticking_height_not_reported": _ratio(self.sticking_missing, self.sticking_true),
        }


def _overlap(span, true: TrueRep) -> float:
    return min(span.end_s, true.concentric[1]) - max(span.start_s, true.concentric[0])


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _errors(error: list[float], sigma: list[float]) -> dict | None:
    if not error:
        return None
    e, s = np.array(error), np.array(sigma)
    return {"n": len(e), "mae": float(np.abs(e).mean()), "bias": float(e.mean()),
            "p95": float(np.percentile(np.abs(e), 95)),
            "within_2_sigma": float((np.abs(e) <= 2 * s).mean()), "median_sigma": float(np.median(s))}
