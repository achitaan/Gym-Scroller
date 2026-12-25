"""Failure analysis: an inspectable list of explanations, each with evidence for and against.

Every pattern gets a support between 0 and 1 from a few ramps over measured quantities. ``likelihood`` is that
support divided by the sum over all patterns, where "inconclusive" always holds a base share that grows when
the data is poor. It is relative support, NOT a calibrated probability: the ramp limits are coaching judgement,
written down here so that they can be read and disputed.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import find_peaks

from second_attempt.analysis.biomechanics import ANGLE_SYSTEMATIC_DEG
from second_attempt.analysis.comparison import divergence_words, rep_indices, subject_and_best
from second_attempt.analysis.segmentation import height_and_velocity
from second_attempt.contracts import (
    Evidence,
    FailureAnalysis,
    FailureHypothesis,
    FailurePattern,
    Lift,
    Measure,
    QualityIssue,
    Rep,
    RepComparison,
    RepOutcome,
    SetMetrics,
    SimilarSet,
    Trajectory,
)

# (no support, full support) for each measured quantity
SLOWDOWN_RAMP = (35.0, 80.0)       # % of peak speed lost in the sticking region; ordinary reps lose some too
LOSS_RAMP = (15.0, 40.0)           # % velocity loss in the set; 15-20 % is a normal hard set
DRIFT_RAMP = (0.015, 0.06)         # m of extra horizontal travel against the best rep
TORSO_RAMP = (5.0, 20.0)           # degrees of extra forward lean at the slowest point
ROM_RAMP = (6.0, 25.0)             # % of range lost from the first to the last completed rep
JUMP_RAMP = (2.5, 10.0)            # % above the heaviest comparable logged set
BASE_DOUBT = 0.25                  # weight of "inconclusive" even with perfect data
LOW_COVERAGE = 0.75                # below this a quarter of the bar path is guesswork
SECOND_DIP_FRACTION = 0.25         # share of peak speed regained and lost again; less can be tracking noise
STAYED_SLOW = 0.2           # the bar won back less than a fifth of the speed it had lost
MIN_FATIGUE_REPS = 3               # two reps cannot show a trend
STALL_WEIGHT = 0.75                # a stop shows WHERE, which alone does not prove WHY

TITLES = {
    FailurePattern.grind_sticking: "The bar slows down at a sticking point",
    FailurePattern.fatigue_decay: "You slowed down over the set",
    FailurePattern.bar_drift: "The bar path changed",
    FailurePattern.hips_rise_first: "You leaned further forward",
    FailurePattern.short_rom: "Your range got shorter",
    FailurePattern.load_jump: "The load was a big jump",
    FailurePattern.inconclusive: "This clip cannot settle it",
}


@dataclass
class Case:
    pattern: FailurePattern
    explanation: str
    support: float = 0.0
    evidence: list[Evidence] = field(default_factory=list)
    against: list[Evidence] = field(default_factory=list)

    def add(self, support: float, text: str, value: Measure | None = None, ref: str | None = None,
            source: str = "video") -> None:
        note = Evidence(text=text, source=source, ref=ref, value=value)
        (self.evidence if support > 0 else self.against).append(note)
        self.support = 1 - (1 - self.support) * (1 - max(support, 0.0))     # independent pieces add up below 1


def ramp(x: float, limits: tuple[float, float]) -> float:
    return float(np.clip((x - limits[0]) / (limits[1] - limits[0]), 0, 1))


def explain(lift: Lift, trajectory: Trajectory, reps: list[Rep], metrics: SetMetrics,
            comparison: RepComparison | None, load_kg: float | None, history: list[SimilarSet],
            issues: Sequence[QualityIssue] = ()) -> FailureAnalysis:
    subject, best = subject_and_best(trajectory, reps)
    blocking = [i for i in issues if i.severity == "blocking"]
    limits = ["Likelihood is relative support between these explanations, not a calibrated probability.",
              "One camera sees bar speed and position. It cannot see muscle force, bracing or how the rep felt."]
    limits += [i.message for i in issues if i.severity == "warn"]
    if subject is None:
        case = Case(FailurePattern.inconclusive, "No rep was fully in view, so there is nothing to explain yet.")
        text = blocking[0].message if blocking else "No rep was seen from start to finish."
        case.add(1.0, text)
        return FailureAnalysis(hypotheses=[_hypothesis(case, 1.0)], summary=text, limits=limits)

    failed = subject.outcome == RepOutcome.failed
    cases = [
        _sticking(lift, trajectory, subject, reps, failed),
        _fatigue(trajectory, subject, reps, metrics, failed),
        _drift(lift, subject, best),
        _hips(lift, subject, best),
        _range(trajectory, reps),
        _load(load_kg, history),
    ]
    if best is None:
        limits.append("There is no second rep to compare with, so drift and lean could not be judged.")
    unclear = any(r.outcome == RepOutcome.uncertain for r in reps)
    doubt = _doubt(subject, metrics, trajectory, blocking, max(c.support for c in cases), failed)
    ranked = sorted([c for c in cases if c.support > 0.02] + [doubt], key=lambda c: (-c.support, c is not doubt))
    total = sum(c.support for c in ranked)
    hypotheses = [_hypothesis(c, c.support / total) for c in ranked]
    return FailureAnalysis(hypotheses=hypotheses, limits=limits,
                           summary=_summary(subject, hypotheses, failed, comparison, unclear))


def _hypothesis(case: Case, likelihood: float) -> FailureHypothesis:
    return FailureHypothesis(pattern=case.pattern, title=TITLES[case.pattern], explanation=case.explanation,
                             likelihood=round(float(np.clip(likelihood, 0, 1)), 3), evidence=case.evidence,
                             counter_evidence=case.against)


def _region(lift: Lift, height: float) -> str:
    """Where in the lift this is, and what makes that position hard."""
    if lift == Lift.squat:
        if height < 20:
            return "just out of the bottom, where your hips and knees are most bent"
        if height < 60:
            return ("a common place to stick in a squat, because the rebound from the bottom has worn off and the "
                    "levers at your hips and knees are still long")
        return "near the top, which is less common in a squat. This clip alone does not show why"
    if lift == Lift.bench:
        if height < 15:
            return "right off the chest, where your chest and front shoulders work from their most stretched position"
        if height < 60:
            return ("in the mid-range, the usual sticking region of a bench press, where the lever at your shoulder "
                    "is long")
        return "in the upper part, where straightening your elbows does more of the work"
    if height < 15:
        return "off the floor, where your legs and hips have to get a still bar moving"
    if height < 65:
        return "between the shins and just above the knees, where your hips and back take over from your legs"
    return "above the knees, where your hips have to finish straightening"


def _sticking(lift: Lift, trajectory: Trajectory, subject: Rep, reps: list[Rep], failed: bool) -> Case:
    height = subject.sticking_height
    ref = f"rep:{subject.index}"
    if height.value is None:
        case = Case(FailurePattern.grind_sticking, "One part of the lift is much slower than the rest.")
        case.add(0, height.reason or "No sticking point was found.", ref=ref)
        return case
    case = Case(FailurePattern.grind_sticking,
                f"The bar {'stopped' if failed else 'slows down'} at about {height.value:.0f}% of the way up: "
                f"{_region(lift, height.value)}.")
    a, b = rep_indices(trajectory, subject)
    y, v = height_and_velocity(trajectory)
    if failed:
        case.add(STALL_WEIGHT, f"Rep {subject.index} stopped at about {height.value:.0f}% of a full rep "
                 "and came back down.", height, ref)
    else:
        i = int(np.argmin(np.abs(y[a:b + 1] - y[a] - height.value / 100 * (y[b] - y[a]))))
        peak = max(float(v[a:a + i + 1].max()), 1e-9)
        lost = 100 * (1 - float(v[a + i]) / peak)
        case.add(0.8 * ramp(lost, SLOWDOWN_RAMP), f"The bar lost {lost:.0f}% of its first peak speed at "
                 f"{height.value:.0f}% of the way up in rep {subject.index}.", height, ref)
        slowest = float(v[a + i])
        won_back = (float(v[a + i:b + 1].max()) - slowest) / max(peak - slowest, 1e-9)
        dips, _ = find_peaks(-v[a + i:b + 1], prominence=SECOND_DIP_FRACTION * peak)
        again = [a + i + int(j) for j in dips if j > 0 and v[a + i + j] <= v[a + i] + 0.1 * peak]
        if again:
            second = 100 * float(y[again[0]] - y[a]) / float(y[b] - y[a])
            case.explanation = (f"The bar slows down twice, first at about {height.value:.0f}% of the way up: "
                                f"{_region(lift, height.value)}.")
            case.evidence.append(Evidence(source="video", ref=ref, text=(
                f"It sped up and then slowed down again at about {second:.0f}%, to a similar or lower speed.")))
        if won_back < STAYED_SLOW:
            case.add(0, "The bar stayed slow after that point too, so it is not only one weak spot.", ref=ref)
    others = [r.sticking_height.value for r in reps
              if r is not subject and r.outcome == RepOutcome.completed and r.sticking_height.value is not None]
    if len(others) >= 2 and case.support > 0:
        typical = float(np.median(others))
        if abs(typical - height.value) <= 12:
            case.add(0.25, f"Your other reps slow down in the same place, around {typical:.0f}%.")
        else:
            case.add(0, f"Your other reps slow down elsewhere, around {typical:.0f}%.")
    return case


def _fatigue(trajectory: Trajectory, subject: Rep, reps: list[Rep], metrics: SetMetrics, failed: bool) -> Case:
    case = Case(FailurePattern.fatigue_decay, "Your last completed rep was slower than your fastest. "
                "That fits fatigue building up in the set more than one weak position.")
    done = [r for r in reps if r.outcome == RepOutcome.completed]
    loss = metrics.velocity_loss
    if loss.value is None:
        return case
    if len(done) + failed < MIN_FATIGUE_REPS:
        case.add(0, "There are too few reps to show a trend.")
        return case
    clear = loss.sigma is None or loss.value > 2 * loss.sigma
    text = f"The last completed rep was {loss.value:.0f}% slower than your fastest."
    case.add(0.85 * ramp(loss.value, LOSS_RAMP) if clear else 0, text, loss)
    speeds = [r.mean_velocity.value for r in done if r.mean_velocity.value is not None]
    if len(speeds) >= 3 and clear:
        falling = float(np.mean(np.diff(speeds) < 0))
        if falling >= 0.75:
            case.add(0.15 * ramp(loss.value, LOSS_RAMP),
                     "Speed fell steadily: " + ", ".join(f"{s:.2f}" for s in speeds) + " m/s.")
        elif falling < 0.5:
            case.add(0, "Speed went up and down between reps instead of falling steadily.")
    return case


def _drift(lift: Lift, subject: Rep, best: Rep | None) -> Case:
    why = {Lift.squat: "forward or back than in your best rep. That can shift the load toward your toes or heels.",
           Lift.bench: "toward your head or feet than in your best rep. That changes the lever at your shoulder, for "
                       "better or worse depending on the direction.",
           Lift.deadlift: "forward or back than in your best rep. A bar further from your legs is harder on your hips "
                          "and back."}[lift]
    case = Case(FailurePattern.bar_drift, f"The bar travelled further {why}")
    if best is None or subject.path_deviation.value is None or best.path_deviation.value is None:
        return case
    extra = subject.path_deviation.value - best.path_deviation.value
    noise = float(np.hypot(subject.path_deviation.sigma or 0, best.path_deviation.sigma or 0))
    text = (f"Horizontal travel was {100 * subject.path_deviation.value:.1f} cm in rep {subject.index} and "
            f"{100 * best.path_deviation.value:.1f} cm in rep {best.index}.")
    case.add(0.8 * ramp(extra, DRIFT_RAMP) if extra > 2 * noise else 0, text, subject.path_deviation,
             f"rep:{subject.index}")
    return case


def _hips(lift: Lift, subject: Rep, best: Rep | None) -> Case:
    case = Case(FailurePattern.hips_rise_first, "Your torso leaned further forward at the slowest point than in "
                "your best rep. That often means the hips came up faster than the chest, which puts more of the work "
                "on your hips and back. The clip measures the lean, not why it happened.")
    if lift == Lift.bench or best is None:
        return case
    now, then = subject.angles_at_sticking.get("torso"), best.angles_at_sticking.get("torso")
    if now is None or then is None or now.value is None or then.value is None:
        return case
    extra = now.value - then.value
    # The offset of the landmarks from the true joints is shared by both reps; only the scatter can fake a difference.
    scatter = float(np.sqrt(sum(max((m.sigma or 0) ** 2 - ANGLE_SYSTEMATIC_DEG**2, 0) for m in (now, then))))
    text = (f"At the slowest point your torso leaned {now.value:.0f} degrees from vertical in rep {subject.index} "
            f"and {then.value:.0f} in rep {best.index} (2D estimate).")
    case.add(0.8 * ramp(extra, TORSO_RAMP) if extra > 2 * scatter else 0, text, now, f"rep:{subject.index}")
    if case.support and abs((subject.sticking_height.value or 0) - (best.sticking_height.value or 0)) > 12:
        case.support *= 0.5
        case.against.append(Evidence(
            text="The two reps were slowest at different heights, and lean changes with height.", source="video"))
    return case


def _range(trajectory: Trajectory, reps: list[Rep]) -> Case:
    case = Case(FailurePattern.short_rom, "The completed reps got shorter, at the bottom or at lockout. "
                "That often happens when a position gets too hard.")
    y, _ = height_and_velocity(trajectory)
    roms = []
    for r in reps:
        if r.outcome == RepOutcome.completed and r.concentric_duration.value is not None:
            a, b = rep_indices(trajectory, r)
            roms.append(float(y[b] - y[a]))
    if len(roms) < MIN_FATIGUE_REPS:
        return case
    change = 100 * (1 - roms[-1] / float(np.median(roms[:2])))
    text = (f"The last completed rep covered {change:.0f}% less range than the first ones." if change >= 1
            else "Range stayed the same from the first to the last completed rep.")
    case.add(0.8 * ramp(change, ROM_RAMP), text)
    return case


def _load(load_kg: float | None, history: list[SimilarSet]) -> Case:
    case = Case(FailurePattern.load_jump, "This load is well above what your log shows for similar sets.")
    logged = [s for s in history if s.set.weight_kg and s.set.reps]
    if not load_kg or not logged:
        return case
    top = max(logged, key=lambda s: s.set.weight_kg)
    jump = 100 * (load_kg / top.set.weight_kg - 1)
    text = (f"{load_kg:g} kg is {jump:.0f}% above your heaviest similar set, {top.set.weight_kg:g} kg x {top.set.reps} "
            f"on {top.day:%d %b %Y}." if jump >= 1 else
            f"You have already logged {top.set.weight_kg:g} kg x {top.set.reps} on {top.day:%d %b %Y}.")
    case.add(0.7 * ramp(jump, JUMP_RAMP), text, ref=f"workout:{top.workout_id}", source="hevy")
    return case


def _doubt(subject: Rep, metrics: SetMetrics, trajectory: Trajectory, blocking, strongest: float,
           failed: bool) -> Case:
    case = Case(FailurePattern.inconclusive, "The evidence does not point clearly to one cause. "
                "Film the next hard set from the side before you change anything.", support=BASE_DOUBT)
    if blocking:
        case.add(0.99, blocking[0].message)
        case.support = max(case.support, strongest + 0.1)
        return case
    if metrics.tracking_coverage < LOW_COVERAGE:
        case.add(0.4, f"The bar was visible in only {100 * metrics.tracking_coverage:.0f}% of frames.")
    if trajectory.y_m is None:
        case.add(0.3, "There is no scale, so speed and drift could not be measured in real units.")
    if metrics.reps_detected == 1:
        case.add(0.25, "One rep shows where the lift was slow, but not whether that is your pattern.")
    if subject.outcome == RepOutcome.uncertain or (failed and subject.outcome_confidence < 0.7):
        case.add(0.25, f"It is not certain that rep {subject.index} was missed.")
    if not case.evidence:
        case.evidence.append(Evidence(source="video", text=(
            "One set is a small sample, even when nothing in it contradicts the leading explanation."
            if strongest > BASE_DOUBT else "Nothing in this set stands out clearly.")))
    return case


def _summary(subject: Rep, ranked: list[FailureHypothesis], failed: bool, comparison: RepComparison | None,
             unclear: bool) -> str:
    lead = ranked[0]
    known = [h for h in ranked if h.pattern != FailurePattern.inconclusive]
    where = subject.sticking_height.value
    if failed:
        start = f"Rep {subject.index} failed" + (f" at about {where:.0f}% of the way up." if where is not None else ".")
    elif subject.outcome == RepOutcome.uncertain:
        start = f"Rep {subject.index} may have been missed. The clip does not settle whether it reached lockout."
    else:
        verdict = "No rep clearly failed." if unclear else "No rep failed."
        start = (f"{verdict} Rep {subject.index} looked hardest"
                 + (f", slowing down at about {where:.0f}% of the way up." if where is not None else "."))
        if comparison is None:                                   # nothing to be harder than
            start = verdict + (f" The bar slowed down at about {where:.0f}% of the way up." if where else "")
    if lead.pattern == FailurePattern.inconclusive:
        hint = f" The best hint so far: {known[0].title[0].lower()}{known[0].title[1:]}." if known else ""
        return f"{start} The cause is not clear from this clip.{hint}"
    gap = comparison.diverges_at.value if comparison else None
    against = f" It falls behind the reference rep {divergence_words(gap)}." if gap is not None else ""
    return f"{start} Best supported explanation: {lead.title[0].lower()}{lead.title[1:]}.{against}"
