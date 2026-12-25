"""Gives every measurement a name an AI can cite, and finds the measurement again by that name.

A ref is "<kind>:<id>/<path>", for example "set:<id>/rep:4/sticking_height", "lift:squat/current_e1rm" or
"test:<id>/effect". A note stores what the server finds under its refs, never what the AI says about them.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import count, zip_longest
from typing import Literal

import numpy as np

from ..analysis.comparison import rep_indices, subject_and_best
from ..analysis.failure import explain
from ..analysis.trajectory import UNKNOWN_SIGMA_MPS
from ..contracts import (
    Basis,
    E1RMPoint,
    Evidence,
    Experiment,
    ExperimentStatus,
    Lift,
    LiftProgress,
    Measure,
    Rep,
    SetAnalysis,
    Trajectory,
)
from ..intelligence.experiments import LIFT_NAME
from .figures import chance, show, shown

REP_MEASURES = {
    "mean_velocity": "Average speed", "peak_velocity": "Top speed", "sticking_velocity": "Speed at the slowest point",
    "sticking_height": "Height of the slowest point", "rom": "Distance the bar travelled",
    "path_deviation": "Horizontal bar drift", "depth": "Hip below knee at the bottom",
    "concentric_duration": "Time on the way up", "eccentric_duration": "Time on the way down",
    "pause_duration": "Pause before the way up"}
SET_MEASURES = {
    "velocity_loss": "Speed lost from the fastest to the last completed rep",
    "best_mean_velocity": "Average speed of the fastest rep", "rom_variability": "Spread of the range between reps"}
RECENT_SESSIONS = 6
OWN_REFERENCE = "Your fastest rep of this set"          # how analysis.comparison starts a label within one clip


@dataclass(frozen=True)
class Fact:
    """Something the app measured or worked out. `text` is always the app's wording, never the user's or an AI's."""
    text: str
    value: Measure | None = None
    source: Literal["video", "hevy", "model"] = "video"
    rep: int | None = None
    display: str | None = None          # for a value that would print as more certain than anything can be

    def shown(self, pounds: bool | None = False) -> str | None:
        if self.value is None or self.value.value is None:
            return None
        return self.display or shown(self.value, pounds)

    @property
    def missing(self) -> str | None:
        """Why there is no value, if a value belongs here."""
        return self.value.reason or "It was not measured." if self.value and self.value.value is None else None


def percent(share: float, reason: str | None = None, basis: Basis = Basis.estimated) -> Measure:
    return Measure(value=100 * share, unit="%", basis=basis, reason=reason)


# ---------- filmed sets ----------
def camera_only(a: SetAnalysis) -> SetAnalysis:
    """The set as if there were no training log. What comes out of here may go to apps that must not see Hevy data.

    The explanations are worked out again by the same rules without the log, instead of cutting sentences out of the
    stored ones: their shares and wording depend on it. A load is the user's own only on a set without a link.
    """
    comparison = a.comparison
    if comparison and not comparison.reference_label.startswith(OWN_REFERENCE):
        comparison = comparison.model_copy(update={       # the stored label can name the load of the other set
            "reference_label": f"Your fastest rep of an earlier filmed set (rep {comparison.reference_rep})"})
    return a.model_copy(update={
        "load_kg": None if a.linked_workout_id else a.load_kg, "linked_workout_id": None,
        "linked_exercise_index": None, "linked_set_index": None, "comparison": comparison,
        "failure": explain(a.lift, a.trajectory, a.reps, a.metrics, comparison, None, [], a.issues)})


@dataclass(frozen=True)
class CurvePoint:
    percent: int                # of the time the rep took on the way up
    height_m: float
    speed: Measure
    reference_mps: float | None         # of the reference rep at the same height, not at the same share of its time


def _on_the_way_up(path: Trajectory, rep: Rep) -> tuple[np.ndarray, ...] | None:
    """Time, height above the start, speed and its uncertainty."""
    if path.v_mps is None or path.v_sigma_mps is None or path.y_m is None:
        return None
    first, last = rep_indices(path, rep)
    t, y, v, sigma = (np.asarray(x[first:last + 1], float) for x in (path.t, path.y_m, path.v_mps, path.v_sigma_mps))
    return (t, y - y[0], v, sigma) if t.size >= 2 else None


def speed_curve(a: SetAnalysis) -> tuple[Rep, list[CurvePoint]] | None:
    """The rep that failed or was slowest, at 21 moments. None without a scale: pixels per second mean nothing.

    The reference is known by height only if it is a rep of this video. A rep of another one is stored without heights.
    """
    subject, best = subject_and_best(a.trajectory, a.reps)
    up = _on_the_way_up(a.trajectory, subject) if subject else None
    if up is None:
        return None
    t, y, v, sigma = up
    share = 100 * (t - t[0]) / (t[-1] - t[0])
    reference = _on_the_way_up(a.trajectory, best) if best else None
    points = []
    for at in range(0, 101, 5):
        noise = float(np.interp(at, share, sigma))
        hidden = noise >= UNKNOWN_SIGMA_MPS / 2
        speed = Measure.missing("m/s", "The bar was hidden at that moment.") if hidden else Measure(
            value=float(np.interp(at, share, v)), unit="m/s", sigma=noise, basis=Basis.measured,
            confidence=subject.mean_velocity.confidence)
        height = float(np.interp(at, share, y))
        points.append(CurvePoint(at, height, speed, _speed_at(height, *reference[1:]) if reference else None))
    return subject, points


def _speed_at(height: float, y: np.ndarray, v: np.ndarray, sigma: np.ndarray) -> float | None:
    """When the bar first got this high. None where it never did, and where it was hidden."""
    if height > y.max():
        return None
    new = np.append(True, y[1:] > np.maximum.accumulate(y)[:-1])
    if np.interp(height, y[new], sigma[new]) >= UNKNOWN_SIGMA_MPS / 2:
        return None
    return float(np.interp(height, y[new], v[new]))


def joints(a: SetAnalysis, rep: Rep) -> dict[str, Measure]:
    """Only a bench press is judged by the elbow. In a squat it holds the bar and says nothing."""
    return {j: angle for j, angle in rep.angles_at_sticking.items() if j != "elbow" or a.lift is Lift.bench}


def set_facts(a: SetAnalysis) -> dict[str, Fact]:
    base = f"set:{a.id}"
    facts = {f"{base}/finding": Fact(a.failure.summary)}
    if a.load_kg is not None:
        logged = a.linked_workout_id is not None
        facts[f"{base}/load"] = Fact("Load of this set", Measure(value=a.load_kg, unit="kg", basis=Basis.logged,
                                                               confidence=1.0), "hevy" if logged else "video")
    for name, words in SET_MEASURES.items():
        facts[f"{base}/metrics/{name}"] = Fact(words, getattr(a.metrics, name))
    facts[f"{base}/metrics/tracking_coverage"] = Fact(
        "Frames in which the plate was seen", percent(a.metrics.tracking_coverage, basis=Basis.measured))
    for rep in a.reps:
        at = f"{base}/rep:{rep.index}"
        facts[f"{at}/outcome"] = Fact(_outcome(rep), rep=rep.index)
        for name, words in REP_MEASURES.items():
            facts[f"{at}/{name}"] = Fact(f"{words}, rep {rep.index}", getattr(rep, name), rep=rep.index)
        for joint, angle in joints(a, rep).items():
            facts[f"{at}/{joint}_angle"] = Fact(f"{_JOINT.get(joint, joint)} at the slowest point, rep {rep.index}",
                                                angle, rep=rep.index)
    for cause in a.failure.hypotheses:
        at = f"{base}/cause/{cause.pattern.value}"
        facts[at] = Fact(f"Support, not a chance, for: {cause.title.rstrip('.')}", source="model", value=percent(
            cause.likelihood, "Support compared with the other explanations. Not a probability."))
        for side, items in (("for", cause.evidence), ("against", cause.counter_evidence)):
            facts |= {f"{at}/{side}:{i}": _quoted(e) for i, e in enumerate(items, 1)}
    if a.comparison:
        subject = a.comparison.subject_rep
        facts[f"{base}/comparison/summary"] = Fact(a.comparison.summary, rep=subject)
        facts[f"{base}/comparison/diverges_at"] = Fact(
            f"Height from which rep {subject} is slower than the reference rep", a.comparison.diverges_at, rep=subject)
    seen: dict[str, Iterator[int]] = {}
    for issue in a.issues:
        number = next(seen.setdefault(issue.code, count(1)))
        facts[f"{base}/problem/{issue.code}" + (f":{number}" if number > 1 else "")] = Fact(issue.message)
    if curve := speed_curve(a):
        rep, points = curve
        for p in points:
            facts[f"{base}/rep:{rep.index}/speed_curve:{p.percent}"] = Fact(
                f"Speed of rep {rep.index} after {p.percent}% of its time on the way up", p.speed, rep=rep.index)
    return facts


_JOINT = {"torso": "Lean of the torso from vertical", "knee": "Knee angle", "hip": "Hip angle", "elbow": "Elbow angle"}


def _outcome(rep: Rep) -> str:
    words = {"completed": "was completed", "failed": "was missed", "uncertain": "may have been missed"}
    return f"Rep {rep.index} {words[rep.outcome.value]}, {chance(rep.outcome_confidence)} sure"


def _quoted(e: Evidence) -> Fact:
    rep = re.fullmatch(r"rep:(\d+)", e.ref or "")
    return Fact(e.text, e.value if e.value and e.value.value is not None else None, e.source,
                int(rep[1]) if rep else None)


# ---------- the training log ----------
def recent_sessions(progress: LiftProgress) -> list[tuple[str, E1RMPoint]]:
    """Newest first, each with the last part of its ref."""
    names: dict[str, Iterator[int]] = {}
    named = []
    for point in progress.points:
        number = next(names.setdefault(str(point.day), count(1)))
        named.append((f"session:{point.day}" + (f":{number}" if number > 1 else ""), point))
    return named[:-RECENT_SESSIONS - 1:-1]


def lift_facts(progress: LiftProgress, pounds: bool = False) -> dict[str, Fact]:
    base, name = f"lift:{progress.lift.value}", LIFT_NAME[progress.lift]
    slope = progress.slope_kg_per_week
    facts = {
        f"{base}/current_e1rm": Fact(f"Estimated {name} max now", progress.current_e1rm, "hevy"),
        f"{base}/trend": Fact(progress.verdict_reason, slope if slope.value is not None else None, "hevy"),
        f"{base}/missed_sets": Fact(f"Missed or failed {name} sets in the last 12 weeks: {progress.missed_sets}",
                                    source="hevy")}
    for day, turn in zip_longest(progress.change_points, progress.change_words, fillvalue=""):
        facts[f"{base}/change_point:{day}"] = Fact(
            f"The {name} trend turned around {day:%d %b %Y}" + (f", {turn}" if turn else ""), source="hevy")
    for ref, point in recent_sessions(progress):
        facts[f"{base}/{ref}"] = Fact(
            f"Estimated {name} max on {point.day:%d %b %Y}, from {best_set(point, pounds)}", point.e1rm, "hevy")
    return facts


def best_set(point: E1RMPoint, pounds: bool) -> str:
    weight = show(Measure(value=point.weight_kg, unit="kg"), pounds)
    return f"{weight} x {point.reps}" + (f" at RPE {point.rpe:g}" if point.rpe is not None else "")


# ---------- tests ----------
def measure_name(e: Experiment) -> str:
    """For the middle of a sentence."""
    return e.metric_label[0].lower() + e.metric_label[1:]


def pass_mark(e: Experiment, pounds: bool = False) -> str:
    amount = show(Measure(value=e.minimum_effect, unit=e.unit), pounds)
    side = "higher" if e.higher_is_better else "lower"
    return f"{e.metric_label} at least {amount} {side} than the trend before the change"


def experiment_facts(e: Experiment, pounds: bool = False) -> dict[str, Fact]:
    """Without the question and the change: an AI may have worded those, and a note must not cite another note."""
    base, source = f"test:{e.id}", "hevy" if e.metric == "e1rm" else "video"
    basis = Basis.estimated if e.metric == "e1rm" else Basis.measured
    before, after = (sum(o.arm == arm for o in e.observations) for arm in ("baseline", "intervention"))
    so_far = " so far" if e.status in (ExperimentStatus.proposed, ExperimentStatus.running) else ""
    facts = {
        f"{base}/pass_mark": Fact(f"Pass mark, fixed before the test: {pass_mark(e, pounds)}", source=source),
        f"{base}/sessions": Fact(f"{after} of {e.sessions_per_arm} planned sessions with the change{so_far}, "
                                 f"{before} before it", source=source)}
    for i, o in enumerate(e.observations, 1):
        side = "before the change" if o.arm == "baseline" else "with the change"
        facts[f"{base}/session:{i}"] = Fact(
            f"{e.metric_label} on {o.day:%d %b %Y}, {side}",
            Measure(value=o.value, unit=e.unit, basis=basis), source)
    if e.result:
        facts[f"{base}/result"] = Fact(e.result.explanation, source=source)
        facts[f"{base}/effect"] = Fact("Difference made by the change, beyond the earlier trend", e.result.effect,
                                       source)
        if (p := e.result.probability_better) is not None:
            said = chance(p)
            capped = said if said.startswith(("over", "under")) else None   # a note shows the value, so cap that too
            facts[f"{base}/probability_better"] = Fact(
                "Chance that sessions with the change are better" + (f" ({capped})" if capped else ""),
                percent(min(0.99, max(0.01, p))), source,
                display=capped)
    return facts
