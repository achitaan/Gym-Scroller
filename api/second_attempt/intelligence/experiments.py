"""One lifter, one change, one pre-registered question.

The design is a baseline phase followed by an intervention phase. The estimate is how far the intervention sessions
sit from where the baseline trend was already heading, so ordinary progress is not credited to the change.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise

import numpy as np
from scipy import stats

from second_attempt.contracts import (
    Basis,
    Evidence,
    ExerciseTemplate,
    Experiment,
    ExperimentArm,
    ExperimentObservation,
    ExperimentResult,
    ExperimentStatus,
    ExperimentVerdict,
    FailurePattern,
    Lift,
    LiftProgress,
    Measure,
    RepOutcome,
    RoutineChange,
    RoutineSet,
    SetAnalysis,
    TrendVerdict,
    UnitSystem,
    Workout,
)

from .lifts import classify, is_variant_of
from .progress import correlation_factor, lift_points, robust_line

MIN_LIKELIHOOD = 0.35       # below this the leading explanation is not clearly ahead of the others
MIN_BASELINE = 5            # a trend line plus a noise estimate needs at least this many sessions
MIN_BASELINE_SPAN = 14      # days; shorter baselines cannot show a trend
MIN_INTERVENTION = 4        # smallest arm that is allowed to reach a verdict
MAX_GAP_DAYS = 21           # a longer break changes strength by itself, so the old trend no longer applies
SESSIONS_PER_ARM = 6        # with about 14 baseline sessions, waiting longer adds more trend error than it removes
BASELINE_DAYS = 112         # older training says little about the current trend
MAX_BASELINE = 24
MIN_E1RM_EFFECT = 0.015     # 1.5% of e1RM: roughly one attempt increment
SAME_LOAD = 0.025           # bar speed is only comparable at the same load
PACE_DAYS = 56              # the last eight weeks say how often you train a lift
MIN_PACE_SESSIONS = 3       # fewer in that time is no pace
LB_KG = 0.45359237
ALPHA = 0.05                # one-sided
RESAMPLES = 2000
SEED = 20260

LIFT_NAME = {Lift.squat: "squat", Lift.bench: "bench press", Lift.deadlift: "deadlift"}


@dataclass(frozen=True)
class _VideoMetric:
    label: str
    unit: str
    higher_is_better: bool
    minimum_effect: float


# Minimum effects sit above the session-to-session spread expected from phone video at 30 to 60 fps.
_VIDEO = {
    "sticking_velocity": _VideoMetric("Speed at the sticking point", "m/s", True, 0.04),
    "mean_velocity_at_load": _VideoMetric("Best rep speed at the same load", "m/s", True, 0.04),
    "path_deviation": _VideoMetric("Horizontal bar drift", "m", False, 0.015),
    "rom_variability": _VideoMetric("Rep-to-rep range of motion spread", "%", False, 2.0),
}


_GRIND, _HIPS = FailurePattern.grind_sticking, FailurePattern.hips_rise_first


@dataclass(frozen=True)
class _Fix:
    """An extra exercise. ``belief`` is the reason and ``how`` the instruction: they must name the same position."""
    words: tuple[str, ...] | None   # title words of the variant to look for; None means the lift itself
    sets: int
    reps: int
    intensity: float                # share of the competition lift's e1RM
    phrase: str
    belief: str
    how: str = ""
    fits: tuple[FailurePattern, ...] = ()       # alternatives only: the findings that ``belief`` answers
    zone: tuple[float, float] = (0, 100)        # ... and where the bar slowed, in % of the way up


_BACK_OFF = _Fix(None, 2, 5, 0.70, "back-off {lift} sets",
                 "More practice of the lift itself, at a weight you control, is the simplest extra training for it.")
# Where a pause belongs in the usual form of the exercise.
_USUAL_PAUSE = {Lift.squat: "at the bottom", Lift.bench: "on your chest", Lift.deadlift: "just off the floor"}
HOLD_FROM = 15              # % of the way up; lower than this, the usual pause is already at the slow part


def _part(height: float) -> str:
    """A height a lifter can find without a ruler."""
    parts = {25: "about a quarter of the way up", 33: "about a third of the way up", 50: "about halfway up",
             67: "about two thirds of the way up", 75: "about three quarters of the way up", 90: "just before lockout"}
    return parts[min(parts, key=lambda p: abs(p - height))]


def _paused(lift: Lift, pattern: FailurePattern, height: float | None) -> _Fix:
    """Paused reps. A sticking point sets where to pause; every other finding gets the pause everybody means."""
    place, words = _USUAL_PAUSE[lift], ("pause", "paused")
    hold = f"Hold still for two seconds {place} in every rep."
    if pattern is _GRIND:
        if height is not None and height >= HOLD_FROM:
            there = _part(height)
            safe = "" if lift is Lift.deadlift else " Set the safety bars first."
            # A stop halfway up is harder than the usual pause, hence the lighter bar.
            effort = "pulling" if lift is Lift.deadlift else "pushing"
            return _Fix(words, 2, 3, 0.70, "paused {lifts}", f"The bar slowed {there}, and a short hold there is "
                        f"practice at holding your position and {effort} from that point.",
                        f"In every rep, stop for one second {there}, where the bar slowed, then finish.{safe}")
        belief = {Lift.deadlift: "Holding the bar just off the floor is practice at keeping your position while it is "
                                 "slow."}.get(lift, f"A pause {place} takes away the rebound, so you have to push "
                                                    "through the slow part without its help.")
        return _Fix(words, 2, 3, 0.75, "paused {lifts}", belief, hold)
    if pattern is _HIPS:
        return _Fix(words, 2, 3, 0.75, "paused {lifts}", f"A pause {place} gives you time to set your back, so that "
                    "your chest and hips can come up together.", hold)
    if pattern is FailurePattern.short_rom:
        belief = f"A pause {place} makes you go all the way down in every rep."
        if lift is Lift.deadlift:                       # it always starts on the floor, so range is lost at the top
            belief, hold = ("A hold at the top makes you finish every rep.",
                            "Hold still for two seconds at the top of every rep.")
    else:
        belief = f"A pause {place} with a lighter bar lets you feel where it is, so the same path is easier to repeat."
    return _Fix(words, 2, 4, 0.65, "lighter paused {lifts}", belief, hold)


# Used in order when the user has no paused variant and the reason fits the finding. All are common assistance lifts.
_ALTERNATIVES: dict[Lift, list[_Fix]] = {
    Lift.squat: [
        _Fix(("front",), 2, 4, 0.60, "front squats", "Front squats make you stay upright and give your legs more of "
             "the work.", fits=(_GRIND, _HIPS)),
        _Fix(("box",), 2, 4, 0.65, "box squats", "A box takes away the rebound and sets the same depth for every rep.",
             "Use a box at your usual depth and stay tight on it.", (_GRIND, FailurePattern.short_rom)),
    ],
    Lift.bench: [
        _Fix(("close",), 2, 5, 0.65, "close-grip bench presses", "A closer grip gives your triceps more of the work "
             "once the bar is off your chest.", fits=(_GRIND,), zone=(HOLD_FROM, 100)),
        _Fix(("spoto",), 2, 4, 0.70, "Spoto presses", "A stop just above your chest takes away the rebound, so you "
             "have to press from a still bar.", "Stop for one second just above your chest.", (_GRIND,), (0, 40)),
    ],
    Lift.deadlift: [
        _Fix(("deficit",), 2, 4, 0.65, "deficit deadlifts", "Standing on a low platform makes the first part of the "
             "pull longer, which is where the bar slowed.", "Stand on a platform 2 to 5 cm high.", (_GRIND,), (0, 30)),
        _Fix(("romanian", "rdl"), 2, 6, 0.55, "Romanian deadlifts", "Romanian deadlifts train your hips and back to "
             "hold their position with a moving bar.", fits=(_GRIND, _HIPS), zone=(HOLD_FROM, 100)),
    ],
}


# What the video measures for each finding, when the log has no baseline to work with.
_METRICS: dict[FailurePattern, str] = {
    FailurePattern.grind_sticking: "sticking_velocity",
    FailurePattern.fatigue_decay: "mean_velocity_at_load",
    FailurePattern.bar_drift: "path_deviation",
    FailurePattern.hips_rise_first: "sticking_velocity",
    FailurePattern.short_rom: "rom_variability",
    FailurePattern.load_jump: "mean_velocity_at_load",
}


# ---------- design ----------
def _find_template(fix: _Fix, lift: Lift, templates: list[ExerciseTemplate],
                   used: list[str]) -> ExerciseTemplate | None:
    if fix.words is None:
        own = [t for t in templates if classify(t) is lift]
        return min(own, key=lambda t: used.index(t.id) if t.id in used else len(used), default=None)
    for template in templates:
        title = template.title.lower()
        # A weight derived from the barbell lift only makes sense on a barbell.
        barbell = (template.equipment or "barbell").lower() == "barbell" and not any(
            w in title for w in ("dumbbell", "smith", "machine", "kettlebell", "band"))
        if barbell and is_variant_of(template) is lift and any(w in title for w in fix.words):
            return template
    return None


def _choose_fix(pattern: FailurePattern, height: float | None, lift: Lift, templates: list[ExerciseTemplate],
                used: list[str]) -> tuple[_Fix | None, ExerciseTemplate | None]:
    if pattern is FailurePattern.load_jump:
        return None, None
    if pattern in (FailurePattern.fatigue_decay, FailurePattern.inconclusive):      # inconclusive: a stall in the log
        return _BACK_OFF, _find_template(_BACK_OFF, lift, templates, used)
    first = _paused(lift, pattern, height)
    for fix in (first, *_ALTERNATIVES[lift]):
        fitting = fix is first or pattern in fix.fits and (pattern is not _GRIND or fix.zone == (0, 100) or (
            height is not None and fix.zone[0] <= height <= fix.zone[1]))
        if fitting and (template := _find_template(fix, lift, templates, used)):
            return fix, template
    return first, None


def _slow_height(analysis: SetAnalysis) -> float | None:
    """Where the bar slowed in the rep that the finding is about, in % of the way up."""
    judged = analysis.comparison.subject_rep if analysis.comparison else None
    missed = [r for r in analysis.reps if r.outcome is RepOutcome.failed]
    rep = next((r for r in analysis.reps if r.index == judged), None) or (missed or analysis.reps or [None])[-1]
    return rep.sticking_height.value if rep else None


def _takes(progress: LiftProgress | None, today: date, before: int) -> str | None:
    """How long the test lasts if you keep training the lift as often as you do now."""
    days = {p.day for p in progress.points if 0 <= (today - p.day).days < PACE_DAYS} if progress else set()
    if len(days) < MIN_PACE_SESSIONS:
        return None
    pace = len(days) * 7 / min(PACE_DAYS, (today - progress.points[0].day).days + 1)    # a new log is shorter
    weeks, half, name = max(1, round((SESSIONS_PER_ARM + before) / pace)), round(2 * pace) / 2, LIFT_NAME[progress.lift]
    often = {0.0: f"less than one {name} session every two weeks", 0.5: f"one {name} session every two weeks",
             1.0: f"one {name} session a week"}.get(half, f"{half:g} {name} sessions a week")
    parts = f": {before} more filmed sessions before the change and {SESSIONS_PER_ARM} with it" if before else ""
    return f"About {weeks} week{'s' * (weeks != 1)} at your logged pace of {often}{parts}."


def _round_load(kg: float, units: UnitSystem) -> float:
    """Nearest weight the lifter can load, never less than the empty bar."""
    step, bar = (5 * LB_KG, 45 * LB_KG) if units is UnitSystem.imperial else (2.5, 20.0)
    return max(bar, round(kg / step) * step)


def _change(fix: _Fix, template: ExerciseTemplate, e1rm: Measure | None, phrase: str,
            units: UnitSystem) -> RoutineChange:
    weight = _round_load(e1rm.value * fix.intensity, units) if e1rm and e1rm.value else None
    return RoutineChange(
        kind="add_exercise", template_id=template.id, title=template.title,
        sets=[RoutineSet(weight_kg=weight, reps=fix.reps) for _ in range(fix.sets)],
        note=f"Second Attempt test: {fix.sets} x {fix.reps}, after your main sets. {fix.how}".rstrip(),
        rationale=f"Adds {phrase} and leaves everything else in the routine alone, so the test has one change.")


def _baseline_points(progress: LiftProgress | None, today: date) -> list[ExperimentObservation]:
    if not progress:
        return []
    start = today - timedelta(days=BASELINE_DAYS)
    if progress.change_points:
        after = [p for p in progress.points if p.day >= progress.change_points[-1]]
        if len(after) >= MIN_BASELINE and (after[-1].day - after[0].day).days >= MIN_BASELINE_SPAN:
            start = max(start, progress.change_points[-1])
    return [ExperimentObservation(day=p.day, arm="baseline", value=p.e1rm.value, source_ref=f"workout:{p.workout_id}")
            for p in progress.points if start <= p.day <= today][-MAX_BASELINE:]


def _baseline_usable(observations: list[ExperimentObservation]) -> bool:
    days = [o.day for o in observations]
    return len(days) >= MIN_BASELINE and (max(days) - min(days)).days >= MIN_BASELINE_SPAN


def design(analysis: SetAnalysis | None, progress: LiftProgress | None, templates: list[ExerciseTemplate],
           now: datetime, id: str, *, units: UnitSystem = UnitSystem.metric) -> Experiment | None:
    """Turn the leading hypothesis of a filmed set, or a stall in the log, into one falsifiable test.

    Returns None when the evidence does not single out something to test.
    """
    if analysis is not None:
        top = analysis.failure.hypotheses[0] if analysis.failure.hypotheses else None
        blocked = any(i.severity == "blocking" for i in analysis.issues)
        if not top or blocked or top.pattern not in _METRICS or top.likelihood < MIN_LIKELIHOOD:
            return None
        lift, pattern, height = analysis.lift, top.pattern, _slow_height(analysis)
        cause, evidence = f"Your filmed set points to this: {top.title.rstrip('.')}.", top.evidence[:4]
        if progress and progress.lift is not lift:
            progress = None
    else:
        if not progress or progress.verdict not in (TrendVerdict.flat, TrendVerdict.declining):
            return None
        lift, pattern, height = progress.lift, FailurePattern.inconclusive, None
        cause = f"Your log shows this: {progress.verdict_reason}"
        evidence = [Evidence(text=progress.verdict_reason, source="hevy", value=progress.slope_kg_per_week,
                             ref=f"workout:{progress.points[-1].workout_id}")]

    today = now.date()
    baseline = _baseline_points(progress, today)
    name = LIFT_NAME[lift]
    if _baseline_usable(baseline):
        metric, label, unit, higher = "e1rm", f"Estimated {name} max", "kg", True
        t = np.array([(o.day - baseline[0].day).days for o in baseline], float)
        y = np.array([o.value for o in baseline])
        noise = robust_line(t, y)[2]
        minimum = math.ceil(max(MIN_E1RM_EFFECT * float(np.median(y)), noise) * 2) / 2
        effort = "Log your sets in Hevy as usual, with RPE if you can. No filming needed."
        before, to_film = "Your logged sessions before the change, trained the way you already train.", 0
    else:
        metric, to_film = _METRICS.get(pattern, "e1rm"), MIN_BASELINE - 1
        video = _VIDEO.get(metric)
        value = _video_value(analysis, metric) if analysis else None
        if not video or value is None or not analysis.load_kg:
            return None
        label, unit, higher, minimum = video.label, video.unit, video.higher_is_better, video.minimum_effect
        baseline = [ExperimentObservation(day=analysis.created_at.date(), arm="baseline", value=value,
                                          source_ref=f"analysis:{analysis.id}")]
        effort = "Film one set at the load of the original set each session, from the same angle."
        before = (f"Film {to_film} more sessions at the same load, over at least two weeks, before you change "
                  "anything. Without them there is nothing to compare against.")

    fix, template = _choose_fix(pattern, height, lift, templates, progress.template_ids if progress else [])
    if fix is None:
        phrase = "smaller load jumps"
        belief = "Smaller steps let you finish reps you would otherwise miss."
        instruction = f"Raise your top {name} set by no more than 2.5% from one session to the next. {effort}"
        changes = []
    else:
        phrase, belief = fix.phrase.format(lift=name, lifts=name + ("es" if name.endswith("s") else "s")), fix.belief
        dose = f"{fix.sets} sets of {fix.reps} {phrase}" if fix.words else f"{fix.sets} {phrase} of {fix.reps} reps"
        what = f"Add {dose} at about {fix.intensity:.0%} of your estimated {name} max"
        instruction = f"{what}, after your main sets. {fix.how} Change nothing else. {effort}".replace("  ", " ")
        changes = []
        if template:
            changes = [_change(fix, template, progress.current_e1rm if progress else None, phrase, units)]
        else:
            instruction += " None of your Hevy exercises match, so add this one yourself."
    direction = "raise" if higher else "reduce"
    amount = f"{100 * minimum / float(np.median([o.value for o in baseline])):.1f}%" if metric == "e1rm" else (
        f"{minimum:g} {unit}")
    # The metric measures the result of the change. Whether the finding was the cause is another question.
    scope = " A pass would show that the change helped, not that this reading of the video was right." * bool(analysis)
    return Experiment(
        id=id, lift=lift, pattern=pattern, metric=metric, metric_label=label, unit=unit, higher_is_better=higher,
        question=f"Do {phrase} {direction} my {label[0].lower() + label[1:]}?",
        hypothesis=f"{cause} {belief} If that is right, your {label[0].lower() + label[1:]} should "
                   f"{'rise' if higher else 'fall'} by at least {amount} beyond your current trend.{scope}",
        minimum_effect=minimum,
        baseline=ExperimentArm(label="Before", instruction=before),
        intervention=ExperimentArm(label=phrase[0].upper() + phrase[1:], instruction=instruction),
        sessions_per_arm=SESSIONS_PER_ARM, status=ExperimentStatus.proposed, observations=baseline, changes=changes,
        evidence=evidence, source_analysis_id=analysis.id if analysis else None,
        is_demo=analysis.is_demo if analysis else False, created_at=now, takes=_takes(progress, today, to_film))


# ---------- observe ----------
def _video_value(analysis: SetAnalysis, metric: str) -> float | None:
    """One number per filmed set. None when it was not measured."""
    done = [r for r in analysis.reps if r.outcome is RepOutcome.completed]
    if metric == "sticking_velocity":
        # First completed rep only: later reps depend on how many were done.
        return done[0].sticking_velocity.value if done else None
    if metric == "mean_velocity_at_load":
        return analysis.metrics.best_mean_velocity.value
    if metric == "path_deviation":
        values = [r.path_deviation.value for r in done if r.path_deviation.value is not None]
        return float(np.median(values)) if values else None
    if metric == "rom_variability":
        return analysis.metrics.rom_variability.value
    return None


def _candidates(exp: Experiment, workouts: list[Workout], analyses: list[SetAnalysis],
                templates: list[ExerciseTemplate]) -> list[tuple[date, float, str]]:
    if exp.metric == "e1rm":
        return [(p.day, p.e1rm.value, f"workout:{p.workout_id}") for p in lift_points(workouts, templates, exp.lift)]
    source = next((a for a in analyses if a.id == exp.source_analysis_id), None)
    if source is None or not source.load_kg:
        return []
    per_day: dict[date, tuple[date, float, str]] = {}
    for a in sorted(analyses, key=lambda a: a.created_at):
        if a.lift is not exp.lift or not a.load_kg or abs(a.load_kg / source.load_kg - 1) > SAME_LOAD:
            continue
        if any(i.severity == "blocking" for i in a.issues):
            continue
        value = _video_value(a, exp.metric)
        if value is not None:  # the first set filmed each day, so extra takes do not add weight
            per_day.setdefault(a.created_at.date(), (a.created_at.date(), value, f"analysis:{a.id}"))
    return list(per_day.values())


def _change_began(exp: Experiment, workouts: list[Workout]) -> date | None:
    """First day the added exercise was logged after the start. The start itself if the test adds no exercise."""
    added = {c.template_id for c in exp.changes if c.kind == "add_exercise"}
    days = [w.start_time.date() for w in workouts if w.start_time.date() > exp.started_on
            and any(e.template_id in added for e in w.exercises)]
    return min(days, default=None)


def observe(exp: Experiment, workouts: list[Workout], analyses: list[SetAnalysis],
            templates: list[ExerciseTemplate]) -> Experiment:
    """Refresh observations from the log. Safe to call repeatedly: each workout or video counts once.

    Sessions up to the start day are baseline. Later sessions join the intervention arm only after the added
    exercise has actually been logged. The arm closes at ``sessions_per_arm`` so nobody can wait for a lucky streak.
    """
    if exp.started_on is None or exp.status not in (ExperimentStatus.running, ExperimentStatus.ready_to_read):
        return exp
    found = sorted(_candidates(exp, workouts, analyses, templates))
    fresh = {ref: value for _, value, ref in found}
    observations = {o.source_ref: o.model_copy(update={"value": fresh.get(o.source_ref, o.value)})
                    for o in exp.observations}
    taken_days = {o.day for o in exp.observations}
    adds_exercise = any(c.kind == "add_exercise" for c in exp.changes)
    began = _change_began(exp, workouts) if adds_exercise else None
    first = min(taken_days, default=exp.started_on - timedelta(days=BASELINE_DAYS))

    def usable() -> bool:
        return _baseline_usable([o for o in observations.values() if o.arm == "baseline"])

    for day, value, ref in found:
        if ref in observations or day < first or (exp.metric != "e1rm" and day in taken_days):
            continue
        if day <= exp.started_on:
            arm = "baseline"
        elif adds_exercise:
            # The session where the exercise first appears cannot yet show its effect.
            arm = "intervention" if began and day > began else "baseline"
        else:
            arm = "intervention" if usable() else "baseline"
        if arm == "intervention" and sum(o.arm == arm for o in observations.values()) >= exp.sessions_per_arm:
            break
        observations[ref] = ExperimentObservation(day=day, arm=arm, value=value, source_ref=ref)
    ordered = sorted(observations.values(), key=lambda o: (o.day, o.source_ref))
    complete = sum(o.arm == "intervention" for o in ordered) >= exp.sessions_per_arm
    return exp.model_copy(update={
        "observations": ordered,
        "status": ExperimentStatus.ready_to_read if complete else ExperimentStatus.running})


# ---------- conclude ----------
_LIMITS = ("This is one lifter, not blinded and not randomised, so sleep, food, stress or simply trying harder during "
           "the test could also explain a difference.")


def conclude(exp: Experiment) -> ExperimentResult:
    """Read the result against the pre-registered minimum effect. Deterministic for the same observations."""
    before = [o for o in exp.observations if o.arm == "baseline"]
    after = [o for o in exp.observations if o.arm == "intervention"]
    n0, n1 = len(before), len(after)
    method = ("Baseline trend line extended into the intervention sessions, residual permutation test "
              f"({RESAMPLES} shuffles, one-sided 5%), residual bootstrap for the probability. Errors are widened when "
              "neighbouring sessions resemble each other.")

    def unreadable(why: str) -> ExperimentResult:
        return ExperimentResult(verdict=ExperimentVerdict.inconclusive, effect=Measure.missing(exp.unit, why),
                                probability_better=None, n_baseline=n0, n_intervention=n1,
                                explanation=f"{why} No verdict either way. {_LIMITS}", method=method)

    if not _baseline_usable(before):
        return unreadable(f"The baseline has {n0} session{'s' * (n0 != 1)}. Removing your existing trend needs at "
                          f"least {MIN_BASELINE} over {MIN_BASELINE_SPAN} days.")
    if n1 < MIN_INTERVENTION:
        return unreadable(f"Only {n1} session{'s' * (n1 != 1)} followed the change. "
                          f"At least {MIN_INTERVENTION} are needed.")

    ordered = sorted(before, key=lambda o: o.day) + sorted(after, key=lambda o: o.day)
    gap = max((b.day - a.day).days for a, b in pairwise(ordered[n0 - 1:]))
    if gap > MAX_GAP_DAYS:
        return unreadable(f"There are {gap} days between two sessions of this test. A break that long changes strength "
                          "by itself, so the change cannot be judged.")
    t = np.array([(o.day - ordered[0].day).days for o in ordered], float)
    y = np.array([o.value for o in ordered]) * (1 if exp.higher_is_better else -1)
    treated = np.arange(n0 + n1) >= n0
    # Coefficient 2 is the mean of the intervention sessions minus the baseline line at the same dates.
    columns = [np.ones_like(t), t - t[~treated].mean(), treated * 1.0]
    if np.ptp(t[treated]) > 0:
        columns.append(treated * (t - t[treated].mean()))
    full = np.column_stack(columns)
    n, dof = len(y), len(y) - full.shape[1]
    solve = np.linalg.pinv(full)
    leverage = float((solve[2] ** 2).sum())
    floor = 1e-9 * max(1.0, float(np.abs(y).max()))

    def statistic(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        coefficients = solve @ values
        rss = ((values - full @ coefficients) ** 2).sum(axis=0)
        return coefficients[2], np.sqrt(np.maximum(rss / dof, floor**2) * leverage)

    effect, error = (float(v) for v in statistic(y))
    residuals = y - full @ (solve @ y)
    widen = correlation_factor(full, residuals, caution=1 / math.sqrt(n))  # one standard error of the estimate
    error *= widen
    rng = np.random.default_rng(SEED)
    reduced = np.column_stack([np.ones_like(t), t - t.mean()])
    expected = reduced @ np.linalg.lstsq(reduced, y, rcond=None)[0]
    order = rng.permuted(np.tile(np.arange(n), (RESAMPLES, 1)), axis=1)
    null_effect, null_error = statistic((expected + (y - expected)[order]).T)
    p_value = (1 + int((null_effect / null_error >= effect / error).sum())) / (RESAMPLES + 1)
    boot = effect + rng.choice(residuals * math.sqrt(n / dof) * widen, (RESAMPLES, n)) @ solve[2]
    probability = float(np.clip((boot > 0).mean(), 1 / RESAMPLES, 1 - 1 / RESAMPLES))

    margin = float(stats.t.ppf(1 - ALPHA, dof)) * error
    if p_value <= ALPHA and effect - margin > 0 and effect >= exp.minimum_effect:
        verdict = ExperimentVerdict.supported
        reading = ("The change came with a gain at least as large as you set out to find, and chance alone rarely does "
                   "that.")
    elif effect + margin < exp.minimum_effect:
        verdict = ExperimentVerdict.not_supported
        reading = "A gain as large as you set out to find is unlikely given these sessions. Try something else."
    else:
        verdict = ExperimentVerdict.inconclusive
        reading = "The sessions fit both a useful gain and no gain. Do not read this as a yes or a no."
    if exp.metric == "e1rm":
        scale, unit = 100 / abs(float(np.mean(y[~treated]))), "%"
    else:
        scale, unit = 1.0, f" {exp.unit}"
    sign = 1 if exp.higher_is_better else -1
    low, high = sorted((sign * (effect - margin) * scale, sign * (effect + margin) * scale))
    digits = 1 if unit in ("%", " %") else 3
    label = exp.metric_label[0].lower() + exp.metric_label[1:]
    explanation = (
        f"{reading} After removing the trend you were already on, your {label} changed by "
        f"{sign * effect * scale:+.{digits}f}{unit} (90% range {low:+.{digits}f} to {high:+.{digits}f}{unit}). "
        f"That compares {n1} test session{'s' * (n1 != 1)} with {n0} baseline sessions, which is a small sample. ")
    if n1 < exp.sessions_per_arm:
        explanation += f"You planned {exp.sessions_per_arm} sessions, so this is an early read. "
    return ExperimentResult(
        verdict=verdict, probability_better=probability, n_baseline=n0, n_intervention=n1,
        effect=Measure(value=sign * effect, unit=exp.unit, sigma=error, basis=Basis.estimated,
                       confidence=float(np.clip(2 * abs(probability - 0.5), 0, 0.95)),
                       reason="Intervention sessions compared with the extended baseline trend."),
        explanation=explanation + _LIMITS, method=method)
