"""Monte Carlo rehearsal of a powerlifting meet, built around the second attempt."""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from scipy.stats import norm

from second_attempt.contracts import Attempt, Basis, Fork, Lift, LiftProgress, Measure, MeetPlan, MeetRequest

from .strength import confidence_from

# Named assumptions. They are judgement calls, not measurements, and every plan lists them.
PLATFORM_DISCOUNT = 0.02     # judged depth, a paused bench and commands cost a little against gym lifts
PLATFORM_SIGMA = 0.02        # how unsure that discount is
DAY_SIGMA = 0.02             # typical day-to-day strength swing before your own log says otherwise
DAY_PRIOR_SESSIONS = 6       # weight of that typical value against your own scatter
ATTEMPT_SIGMA = 0.01         # one attempt to the next on the same day: setup, bar path, nerves
MIN_INCREMENT_KG = 0.25     # the smallest discs made; finer steps only make the search slow
BAR_KG = 20.0

# Lowest acceptable chance of making each planned attempt.
FLOORS = {"safe": (0.97, 0.88, 0.60), "balanced": (0.93, 0.78, 0.45), "aggressive": (0.88, 0.65, 0.28)}

# DOTS (BVDK, 2019): 500 / polynomial(bodyweight), constant term first, then the valid bodyweight range.
_DOTS = {
    "male": ((-307.75076, 24.0900756, -0.1918759221, 0.0007391293, -0.000001093), 40.0, 210.0),
    "female": ((-57.96288, 13.6175032, -0.1126655495, 0.0005158568, -0.0000010706), 40.0, 150.0),
}


def dots(total_kg: float, bodyweight_kg: float, sex: str) -> float:
    coefficients, low, high = _DOTS[sex]
    bodyweight = min(high, max(low, bodyweight_kg))
    return 500 * total_kg / sum(c * bodyweight**i for i, c in enumerate(coefficients))


@dataclass(frozen=True)
class Strength:
    """Meet-day strength on one lift: normal(mean, sd), plus independent noise on every attempt."""
    mean: float
    sd: float
    attempt_sd: float

    def p_make(self, weight: float) -> float:
        return float(norm.cdf((self.mean - weight) / math.hypot(self.sd, self.attempt_sd)))


def meet_day_strength(progress: LiftProgress) -> Strength | None:
    e1rm = progress.current_e1rm
    if e1rm.value is None or e1rm.value <= 0:
        return None
    fitted = [mean for _, mean, _, _ in progress.fitted]
    offset = len(progress.points) - len(fitted)
    scatter = np.array([p.e1rm.value / m - 1 for p, m in zip(progress.points[offset:], fitted, strict=True)][-20:])
    # Clipped so that one deload week does not look like a weak day.
    observed = float((np.clip(scatter, -0.06, 0.06) ** 2).sum())
    day = math.sqrt((DAY_PRIOR_SESSIONS * DAY_SIGMA**2 + observed) / (DAY_PRIOR_SESSIONS + len(scatter)))
    estimate = (e1rm.sigma or 0.04 * e1rm.value) / e1rm.value
    mean = e1rm.value * (1 - PLATFORM_DISCOUNT)
    return Strength(mean, mean * math.sqrt(day**2 + estimate**2 + PLATFORM_SIGMA**2), mean * ATTEMPT_SIGMA)


@dataclass(frozen=True)
class _Belief:
    """Strength on a grid with weights, so that a missed opener can update it."""
    grid: np.ndarray
    weights: np.ndarray
    attempt_sd: float

    @classmethod
    def of(cls, s: Strength, missed_kg: float | None = None, misses: int = 0) -> _Belief:
        z = np.linspace(-5, 5, 201)
        weights = norm.pdf(z)
        belief = cls(s.mean + s.sd * z, weights / weights.sum(), s.attempt_sd)
        for _ in range(misses if missed_kg is not None else 0):
            belief = belief.after(missed_kg, made=False)
        return belief

    def after(self, weight: float, made: bool) -> _Belief:
        """What one more result says about the day."""
        weights = self.weights * norm.cdf((self.grid - weight) * (1 if made else -1) / self.attempt_sd)
        if weights.sum() == 0:      # nobody on this grid could have done that, so take whoever comes closest
            weights = (self.grid == (self.grid.max() if made else self.grid.min())) * 1.0
        return _Belief(self.grid, weights / weights.sum(), self.attempt_sd)

    def make(self, weight: np.ndarray | float) -> np.ndarray:
        """Chance of the lift at each strength on the grid: shape (..., grid)."""
        return norm.cdf((self.grid - np.asarray(weight, float)[..., None]) / self.attempt_sd)

    def p_make(self, weight: float) -> float:
        return float(self.make(weight) @ self.weights)


def _outcome(p: list[np.ndarray], w: list[np.ndarray], secured: float) -> tuple[np.ndarray, np.ndarray]:
    """Expected best lift, and chance of missing every attempt, when a miss is repeated at the same weight."""
    def value(step: int, left: int, best: np.ndarray | float) -> np.ndarray:
        if left == 0 or step == len(p):
            return best + 0 * p[0]
        here = w[step][..., None]
        return p[step] * value(step + 1, left - 1, here) + (1 - p[step]) * value(step, left - 1, best)

    return value(0, len(p), secured), (1 - p[0]) ** len(p)


def _choose(belief: _Belief, fixed: list[float], count: int, floors: tuple[float, ...], minimum: float,
            increment: float, others_kg: float, secured: float = 0.0) -> list[float]:
    """Best plan of ``count`` attempts, starting with any ``fixed`` ones.

    ``others_kg`` is what a bomb-out would forfeit; ``secured`` is a good lift already on the board.
    """
    if len(fixed) >= count:
        return fixed[:count]
    spread = math.sqrt(float(belief.weights @ (belief.grid - belief.weights @ belief.grid) ** 2) + belief.attempt_sd**2)
    centre = float(belief.weights @ belief.grid)
    stride = max(1, math.ceil(5.5 * spread / increment / 45))
    # Whole numbers of increments: a typed attempt can sit between two of them, the ones planned after it must not.
    low = math.ceil(max(minimum, centre - 3.5 * spread, BAR_KG) / increment - 1e-9)
    high = max(low, math.floor((centre + 2 * spread) / increment))
    grid = increment * np.arange(low, high + 1, stride)
    makes = belief.make(grid)
    chance = makes @ belief.weights
    floor_at = floors[-count:]
    axes = [np.array([f]) if i < len(fixed) else grid for i, f in enumerate(fixed + [0.0] * (count - len(fixed)))]
    p_axes = [belief.make(a) if i < len(fixed) else makes for i, a in enumerate(axes)]
    ok_axes = [np.ones(1, bool) if i < len(fixed) else chance >= floor_at[i] for i in range(count)]
    index = np.stack(np.meshgrid(*(np.arange(len(a)) for a in axes), indexing="ij"), -1).reshape(-1, count)
    weights = np.stack([axes[i][index[:, i]] for i in range(count)], -1)
    allowed = np.all(np.diff(weights, axis=1) >= 0, axis=1)
    allowed &= np.all(np.stack([ok_axes[i][index[:, i]] for i in range(count)], -1), axis=1)
    if not allowed.any():  # floors cannot be met above the weight already on record: repeat it
        last = fixed[-1] if fixed else float(grid[0])
        return fixed + [last] * (count - len(fixed))
    index, weights = index[allowed], weights[allowed]
    best, nothing = _outcome([p_axes[i][index[:, i]] for i in range(count)], [weights[:, i] for i in range(count)],
                             secured)
    utility = best @ belief.weights - others_kg * (nothing @ belief.weights)
    return [float(x) for x in weights[int(np.argmax(utility))]]


def _simulate(belief: _Belief, weights: list[float], n: int, rng: np.random.Generator) -> np.ndarray:
    """Best good lift per simulated meet; 0 when every attempt misses. A miss is repeated, never lowered."""
    strength = rng.choice(belief.grid, n, p=belief.weights)
    strength = strength + rng.uniform(-0.5, 0.5, n) * (belief.grid[1] - belief.grid[0])
    plan = np.array([*weights, 0.0])
    step, best = np.zeros(n, int), np.zeros(n)
    for _ in weights:
        made = strength + rng.normal(0, belief.attempt_sd, n) >= plan[step]
        best = np.where(made, plan[step], best)
        step = step + made
    return best


def _checked_overrides(req: MeetRequest, lift: Lift) -> list[float]:
    typed = req.overrides_kg.get(lift, [])
    if len(typed) > 3:
        raise ValueError(f"You get three attempts per lift, but {len(typed)} were given for {lift}.")
    if any(not math.isfinite(w) or w <= 0 for w in typed):
        raise ValueError(f"Attempts for {lift} must be above zero.")
    if any(b < a for a, b in zip(typed, typed[1:], strict=False)):
        raise ValueError(f"Attempts for {lift} go down. The bar can stay the same or go up, never down.")
    return list(typed)


def second_attempt_options(progress: LiftProgress, opener_kg: float, *, opener_made: bool = True,
                           increment_kg: float = 2.5) -> dict[str, Attempt]:
    """What to put on the bar second, for each strategy. After a missed opener the answer is to repeat it."""
    strength = meet_day_strength(progress)
    if strength is None:
        return {}
    options = {}
    for name, floors in FLOORS.items():
        if opener_made:
            belief = _Belief.of(strength).after(opener_kg, made=True)
            weight = _choose(belief, [], 2, floors, opener_kg + increment_kg, increment_kg, 0.0, opener_kg)[0]
        else:
            belief, weight = _Belief.of(strength, opener_kg, 1), opener_kg
        options[name] = Attempt(lift=progress.lift, number=2, weight_kg=weight, p_make=belief.p_make(weight))
    return options


def _forks(lift: Lift, belief: _Belief, first: int, weights: list[float], floors: tuple[float, ...],
           increment: float, technical: bool) -> list[Fork]:
    """Both ways on from every attempt but the last, along the path where the earlier ones are good.

    A miss is repeated. A good lift goes on to the planned weight, or at least one step up: taking the same weight
    twice cannot raise a total.
    """
    out = []
    for i, (weight, planned) in enumerate(pairwise(weights)):
        made = belief.after(weight, made=True)
        missed = belief if technical else belief.after(weight, made=False)
        up = planned if planned > weight else _choose(made, [], len(weights) - i - 1, floors, weight + increment,
                                                      increment, 0.0, weight)[0]
        number = first + i
        out.append(Fork(lift=lift, after=number,
                        if_made=Attempt(lift=lift, number=number + 1, weight_kg=up, p_make=made.p_make(up)),
                        if_missed=Attempt(lift=lift, number=number + 1, weight_kg=weight,
                                          p_make=missed.p_make(weight))))
        belief = made
    return out


def _miss_note(lift: Lift, reason: str | None, left: int) -> str:
    what = {
        "technical": f"You missed the {lift} opener on depth, a command or the groove, so your {lift} strength is left "
                     "as it was. The chances do not count that the same mistake can happen again.",
        "strength": f"You said the {lift} opener was too heavy, so your {lift} strength was revised down.",
    }.get(reason, f"We assume that the {lift} opener was missed because it was too heavy, so your {lift} strength was "
                  "revised down. If it was depth, a command or the groove, say so and the strength stays as it was.")
    return what + (" The bar cannot go below that weight, so the default is to repeat it." if left else "")


def plan(req: MeetRequest, progress: dict[Lift, LiftProgress], seed: int = 7) -> MeetPlan:
    """Choose attempts and simulate the day. Lifts without data are reported as missing, never guessed."""
    if not math.isfinite(req.increment_kg) or req.increment_kg < MIN_INCREMENT_KG:
        raise ValueError(f"The plate increment must be at least {MIN_INCREMENT_KG} kg.")
    lifts = list(dict.fromkeys(req.lifts))
    known: dict[Lift, Strength] = {}
    for lift in lifts:
        if lift in progress and (s := meet_day_strength(progress[lift])):
            known[lift] = s
    missing = [lift for lift in lifts if lift not in known]
    rng = np.random.default_rng(seed)
    floors = FLOORS[req.strategy]
    totals, bombed = np.zeros(req.simulations), np.zeros(req.simulations, bool)
    attempts: list[Attempt] = []
    forks: list[Fork] = []
    notes: list[str] = []

    for lift, strength in known.items():
        typed = _checked_overrides(req, lift)
        misses = req.missed_openers.get(lift, 0)
        if not 0 <= misses <= 3:
            raise ValueError(f"Missed openers for {lift} must be between 0 and 3.")
        recent = progress[lift].points[-8:]
        if recent and all(p.rpe is None for p in recent):
            notes.append(f"Your recent {lift} sets have no RPE, so the max behind these attempts is a cautious guess. "
                         "Your real chances are probably higher.")
        others = sum(s.mean for other, s in known.items() if other is not lift)
        belief, technical = _Belief.of(strength), False
        if misses:
            opener = typed[0] if typed else _choose(belief, [], 3, floors, BAR_KG, req.increment_kg, others)[0]
            technical = req.miss_reasons.get(lift) == "technical"
            if not technical:
                belief = _Belief.of(strength, opener, misses)
            left = 3 - misses
            chosen = typed[1:1 + left] or [opener] * min(1, left)
            notes.append(_miss_note(lift, req.miss_reasons.get(lift), left))
        else:
            opener, left, chosen = BAR_KG, 3, typed
        if left:
            weights = _choose(belief, chosen, left, floors, opener, req.increment_kg, others)
            attempts += [Attempt(lift=lift, number=3 - left + i + 1, weight_kg=w, p_make=belief.p_make(w))
                         for i, w in enumerate(weights)]
            forks += _forks(lift, belief, 4 - left, weights, floors, req.increment_kg, technical)
            best = _simulate(belief, weights, req.simulations, rng)
        else:
            best = np.zeros(req.simulations)
        totals += best
        bombed |= best == 0
    totals[bombed] = 0

    p10, p50, p90 = (float(v) for v in np.percentile(totals, [10, 50, 90])) if known else (0.0, 0.0, 0.0)
    complete = set(known) == set(Lift)
    score = dots(p50, req.bodyweight_kg, req.sex) if complete and req.sex and req.bodyweight_kg and p50 > 0 else None
    return MeetPlan(
        attempts=attempts, expected_total_kg=float(totals.mean()) if known else 0.0, total_p10_kg=p10, total_p50_kg=p50,
        total_p90_kg=p90, p_bomb_out=float(bombed.mean()) if known else 0.0,
        histogram=_histogram(totals, bombed) if known else [], dots_p50=score,
        strength={lift: Measure(value=s.mean, unit="kg", sigma=s.sd, basis=Basis.estimated,
                                confidence=confidence_from(s.sd / s.mean),
                                reason="Estimated max from your log, adjusted for the platform.")
                  for lift, s in known.items()},
        assumptions=_assumptions(req, missing, complete) + notes, missing_lifts=missing, forks=forks)


def _histogram(totals: np.ndarray, bombed: np.ndarray, bins: int = 30) -> list[tuple[float, float]]:
    """(total, probability) pairs summing to 1. Bomb-outs are their own bar at zero."""
    bars = [(0.0, float(bombed.mean()))] if bombed.any() else []
    good = totals[~bombed]
    if good.size:
        counts, edges = np.histogram(good, bins=bins if np.ptp(good) > 1e-6 else 1)
        centres = (edges[:-1] + edges[1:]) / 2
        bars += [(float(x), float(c / totals.size)) for x, c in zip(centres, counts, strict=True) if c]
    return bars


def _assumptions(req: MeetRequest, missing: list[Lift], complete: bool) -> list[str]:
    opener, second, third = FLOORS[req.strategy]
    lines = [
        f"Platform lifts are assumed {PLATFORM_DISCOUNT:.0%} below your gym estimate, give or take "
        f"{PLATFORM_SIGMA:.0%}. This is our assumption, not something we measured.",
        "Your strength on the day varies as much as your logged sessions do around their trend.",
        "Estimated maxes come from rep formulas. If you have a recent true single, trust that more.",
        "The second and third attempts are for when the one before was good. After a miss, the same weight is "
        "repeated. Three misses on a lift end the meet with a total of zero.",
        f"This {req.strategy} plan keeps the opener at {opener:.0%} or better, the second at {second:.0%} "
        f"and the third at {third:.0%}, then picks the highest expected total. Attempts you type yourself are used as "
        "they are.",
        "The chance of an attempt in the plan does not depend on how earlier attempts went. Only a chance given for "
        "after a good lift or after a miss counts that result. Fatigue between lifts is not modelled.",
    ]
    if missing:
        names = ", ".join(missing)
        lines.append(f"No usable data for: {names}. The total covers only the lifts shown.")
    if req.sex and req.bodyweight_kg and not complete:
        lines.append("DOTS needs a full squat, bench press and deadlift total, so it is not shown.")
    return lines
