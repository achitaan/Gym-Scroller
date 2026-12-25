"""Estimated one-rep max from a logged set.

Mean of Epley (1985), w * (1 + r / 30), and Brzycki (1993), w * 36 / (37 - r), where r is reps performed plus
reps in reserve (10 - RPE) when an RPE was logged. An estimate from a population formula, not a tested max.
"""
from __future__ import annotations

import math

from second_attempt.contracts import Basis, LoggedSet, Measure, SetType

MAX_REPS = 10            # both formulas drift apart from tested maxes quickly beyond ten reps
MAX_EFFECTIVE_REPS = 12  # same limit after adding reps in reserve
MIN_RPE = 6.0            # below this, lifters cannot judge reps in reserve usefully
SIGMA_SINGLE = 0.01      # relative: day-of-test repeatability of a true single
SIGMA_PER_REP = 0.006    # relative, per effective rep above one: individual rep endurance differs
SIGMA_RPE = 0.02         # relative: about two thirds of a rep of error in the RPE rating
SIGMA_NO_RPE = 0.05      # relative: reps left in the tank are simply unknown, give or take one and a half
ASSUMED_RPE = 9.0        # stand-in for a lifter who never logs it; reading every set as all-out is 6% too low

METHOD = "Mean of the Epley and Brzycki formulas, using reps in reserve from RPE when you logged it."


def formula(weight_kg: float, effective_reps: float) -> float:
    if effective_reps <= 1:
        return weight_kg
    epley = weight_kg * (1 + effective_reps / 30)
    brzycki = weight_kg * 36 / (37 - effective_reps)
    return (epley + brzycki) / 2


def confidence_from(relative_sigma: float) -> float:
    """Plain mapping for display: 1% error reads 0.9, 5% reads 0.5, 9% or worse reads 0.1."""
    return min(0.95, max(0.1, 1 - 10 * relative_sigma))


def e1rm(weight_kg: float | None, reps: int | None, rpe: float | None = None, *, to_failure: bool = False) -> Measure:
    if not weight_kg or weight_kg <= 0:
        return Measure.missing("kg", "No weight was logged for this set.")
    if not reps or reps < 1:
        return Measure.missing("kg", "No completed reps were logged for this set.")
    if reps > MAX_REPS:
        return Measure.missing("kg", f"Sets above {MAX_REPS} reps do not predict a one-rep max well.")
    if rpe is None and to_failure:
        rpe = 10.0
    if rpe is not None and not MIN_RPE <= rpe <= 10:
        return Measure.missing("kg", "The logged RPE is too low to estimate a max from.")
    effective = reps + (10 - rpe if rpe is not None else 0)
    if effective > MAX_EFFECTIVE_REPS:
        return Measure.missing("kg", "This set was too far from failure to estimate a max from.")
    if rpe is None:
        effort, note = SIGMA_NO_RPE, " No RPE was logged, so the set is treated as close to failure and may read low."
    else:
        effort, note = (0.0 if to_failure else SIGMA_RPE), ""
    relative = math.hypot(SIGMA_SINGLE + SIGMA_PER_REP * (effective - 1), effort)
    value = formula(weight_kg, effective)
    return Measure(value=value, unit="kg", sigma=value * relative, confidence=confidence_from(relative),
                   basis=Basis.estimated, reason=METHOD + note)


def set_e1rm(logged: LoggedSet, assumed_rpe: float | None = None) -> Measure:
    """``assumed_rpe`` stands in for a missing RPE. The estimate stays as uncertain as any set without one."""
    if logged.type in (SetType.warmup, SetType.dropset):
        return Measure.missing("kg", "Warm-up and drop sets are not used.")
    if logged.rpe is None and assumed_rpe is not None and logged.type is SetType.normal:
        assumed = e1rm(logged.weight_kg, logged.reps, assumed_rpe)
        if assumed.value is not None:
            sigma = assumed.value * math.hypot(assumed.sigma / assumed.value, SIGMA_NO_RPE)
            return assumed.model_copy(update={
                "sigma": sigma, "confidence": confidence_from(sigma / assumed.value),
                "reason": f"{METHOD} No RPE was logged, so RPE {assumed_rpe:g} was assumed."})
    return e1rm(logged.weight_kg, logged.reps, logged.rpe, to_failure=logged.type is SetType.failure)


def is_missed(logged: LoggedSet) -> bool:
    """Marked as failure in Hevy, or logged with weight and zero reps."""
    if logged.type is SetType.warmup:
        return False
    return logged.type is SetType.failure or (bool(logged.weight_kg) and logged.reps == 0)
