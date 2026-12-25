"""Evidence engine behind the daily brief: collect signals, propose candidates, keep the few that matter most.

Every rule is readable below. There is no language model and nothing is learned from your data.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
from statistics import median

from second_attempt.contracts import (
    CoachBrief,
    Evidence,
    ExerciseTemplate,
    Experiment,
    ExperimentStatus,
    ExperimentVerdict,
    FailurePattern,
    Lift,
    LiftProgress,
    LoggedSet,
    Recommendation,
    SetAnalysis,
    SetType,
    TrendVerdict,
    UnitSystem,
    Workout,
)

from .experiments import (
    LIFT_NAME,
    MAX_GAP_DAYS,
    MIN_BASELINE,
    MIN_BASELINE_SPAN,
    MIN_LIKELIHOOD,
    SESSIONS_PER_ARM,
    design,
    observe,
)
from .lifts import exercise_lift, index_templates
from .progress import WINDOW_DAYS, exercise_points, fit_trend
from .strength import is_missed

MAX_RECOMMENDATIONS = 3
RECENT_DAYS = 28  # four weeks: misses, filmed sets and RPE habits older than this may no longer apply
CONCLUDED_DAYS = 42  # a finished test stays worth mentioning for one more block
LAYOFF_DAYS = 14  # after about two weeks off, resuming at the old load is a poor bet
# Days off and the share of old working weights to restart at. Cautious convention, not a measurement.
RESTART = ((182, 60), (84, 70), (28, 80), (0, 90))
USUAL_GAPS = 12  # recent gaps between workouts that say what is normal for you
QUIET_DAYS = 21  # a lift not trained for three weeks is not on a plan, so advice on its trend would be out of date
SPIKE_RATIO = 1.5  # last 7 days against the average of the four weeks before
SPIKE_ACTIVE_WEEKS = 3  # of those four, otherwise there is no usual week to compare with
SPIKE_MIN_SETS = 10  # below this a ratio is meaningless
RPE_SHARE = 0.4  # below this share of top sets with RPE, max estimates get noticeably wider
RPE_MIN_SETS = 4

ACTIVE = (ExperimentStatus.running, ExperimentStatus.ready_to_read)

# How much acting on each signal is expected to help, 0 to 1. Judgement calls, scaled by the evidence's confidence.
# A clear finding from a filmed set outranks everything except your own tests and a break from training.
_USEFULNESS = {
    "read_result": 1.0,
    "hypothesis": 1.0,
    "running": 0.95,
    "layoff": 0.95,
    "proposed": 0.9,
    "declining": 0.7,
    "spike": 0.7,
    "missed": 0.7,
    "refilm": 0.65,
    "stall": 0.65,
    "concluded": 0.6,
    "accessory": 0.5,
    "accessory_stall": 0.5,
    "unclear": 0.5,
    "first_step": 0.5,
    "film": 0.45,
    "log_rpe": 0.4,
    "meet": 0.4,
    "keep_going": 0.3,
}
_ADDS_WORK = {"hypothesis", "proposed", "stall", "accessory_stall"}  # never while volume has just jumped
_FINE_WHILE_RETURNING = {"layoff", "read_result", "concluded", "log_rpe"}  # everything else assumes normal training
_WHOLE_LOG = {"layoff", "spike", "log_rpe"}  # about all training; their lift only says which history to open


@dataclass(frozen=True)
class _Candidate:
    signal: str
    headline: str
    recommendation: Recommendation

    @property
    def score(self) -> float:
        return _USEFULNESS[self.signal] * (0.5 + 0.5 * self.recommendation.confidence)

    def repeats(self, other: _Candidate) -> bool:
        """Same lift, or the same kind of instruction, as one already chosen."""
        mine, theirs = self.recommendation, other.recommendation
        same_lift = mine.lift and mine.lift is theirs.lift and not {self.signal, other.signal} & _WHOLE_LOG
        return bool(same_lift) or (mine.kind == theirs.kind and mine.kind != "load") or self.signal == other.signal


def _candidate(
    signal: str,
    headline: str,
    title: str,
    body: str,
    kind: str,
    confidence: float,
    evidence: list[Evidence],
    limits: list[str],
    lift: Lift | None = None,
    action: str = "none",
    experiment: Experiment | None = None,
) -> _Candidate:
    return _Candidate(
        signal,
        headline,
        Recommendation(
            id="-".join(filter(None, (signal, lift))),
            title=title,
            body=body,
            priority=1,
            lift=lift,
            kind=kind,
            evidence=evidence,
            confidence=confidence,
            limits=limits,
            action=action,
            experiment=experiment,
        ),
    )


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _date(day: date) -> str:
    return f"{day.day} {day:%B}"


def _day(workout: Workout) -> date:
    return workout.start_time.date()


def _change_name(exp: Experiment) -> str:
    """The tested change in the middle of a sentence. Names such as Romanian and Spoto keep their capital."""
    label = exp.intervention.label
    return label if label.startswith(("Romanian", "Spoto")) else label[0].lower() + label[1:]


# ---------- your tests ----------
def _from_experiments(
    experiments: list[Experiment], known: set[str], falling: set[Lift], today: date
) -> list[_Candidate]:
    out = []
    for exp in experiments:
        name, change = LIFT_NAME[exp.lift], _change_name(exp)
        source = "hevy" if exp.metric == "e1rm" else "video"
        refs = [o.source_ref for o in exp.observations if o.source_ref in known]  # you may have deleted a workout
        ref = refs[-1] if refs else f"experiment:{exp.id}"
        done = sum(o.arm == "intervention" for o in exp.observations)
        counted = Evidence(
            text=f"{done} of {_count(exp.sessions_per_arm, 'session')} counted since the change.",
            source=source,
            ref=ref,
        )
        if exp.status is ExperimentStatus.ready_to_read:
            out.append(
                _candidate(
                    "read_result",
                    f"Your {name} test has all its sessions.",
                    f"Read your {name} test result",
                    "Your sessions can now say whether the change helped, or that it is too close to call.",
                    "experiment",
                    0.95,
                    [counted],
                    ["One lifter and few sessions, so an unclear answer is common."],
                    exp.lift,
                    "open_experiment",
                )
            )
        elif exp.status is ExperimentStatus.running:
            out.append(_running(exp, name, change, done, counted, exp.lift in falling))
        elif exp.status is ExperimentStatus.proposed:
            out.append(
                _candidate(
                    "proposed",
                    f"Your {name} test is ready to start.",
                    f"Start testing {change}",
                    f"{_dose(exp)} Nothing is counted until you start the test.",
                    "experiment",
                    0.9,
                    exp.evidence[:2],
                    ["It is a guess worth testing, not a known fix."],
                    exp.lift,
                    "open_experiment",
                )
            )
        elif exp.status is ExperimentStatus.concluded and exp.result and exp.observations:
            if (today - exp.observations[-1].day).days <= CONCLUDED_DAYS:
                out.append(_concluded(exp, name, change, source, ref))
    return out


def _dose(exp: Experiment) -> str:
    """What to add, in one sentence. How to do it is on the page of the test, which comes before the start."""
    return re.split(r"(?<=[.!?])\s", exp.intervention.instruction, maxsplit=1)[0]


def _running(exp: Experiment, name: str, change: str, done: int, counted: Evidence, falling: bool) -> _Candidate:
    before = [o.day for o in exp.observations if o.arm == "baseline"]
    span = (max(before) - min(before)).days if before else 0
    if not done and (len(before) < MIN_BASELINE or span < MIN_BASELINE_SPAN):
        left = max(1, MIN_BASELINE - len(before))
        headline = f"Your {name} test needs {_count(left, 'more session')} before you change anything."
        body = (
            f"Train as you do now and film {_count(left, 'more session')} at the same load first. You need "
            f"{MIN_BASELINE} in total, spread over at least two weeks. Without them there is nothing to compare "
            "against."
        )
        title = f"Finish the first half of your {name} test"
    else:
        left = max(1, exp.sessions_per_arm - done)
        headline = f"Your {name} test has {_count(left, 'session')} to go."
        body = f"{_dose(exp)} Starting another test now would spoil the comparison."
        title = f"Stick with {change}"
        added = next((c.title for c in exp.changes if c.kind == "add_exercise" and c.title), None)
        if added and not done:
            body += f" Sessions count from the one after you first log {added}."
        if falling:
            body += f" Your {name} max is falling at the moment. If the main sets keep getting worse, stop the test."
    return _candidate(
        "running",
        headline,
        title,
        body,
        "experiment",
        0.9,
        [counted],
        ["You get no early verdict. Reading a test too soon makes chance look like progress."],
        exp.lift,
        "open_experiment",
    )


def _concluded(exp: Experiment, name: str, change: str, source: str, ref: str) -> _Candidate:
    result = exp.result
    title, body = {
        ExperimentVerdict.supported: (
            f"Keep your {change}",
            "The gain was at least as large as you set out to find. Leave the change in for another block before you "
            f"touch anything else in your {name} training.",
        ),
        ExperimentVerdict.not_supported: (
            f"Drop the {change}",
            "A gain as large as you set out to find is unlikely given your sessions. Take the change out and spend the "
            "effort elsewhere.",
        )
        if exp.pattern is not FailurePattern.load_jump
        else (
            "Choose load jumps by feel again",
            "Smaller jumps alone did not bring the gain you set out to find. That is no reason for jumps you miss: "
            "keep to weights you expect to finish.",
        ),
        ExperimentVerdict.inconclusive: (
            f"Treat the {change} as optional",
            "Your sessions fit both a useful gain and no gain. Keep the change if you like it, but do not build your "
            "plan on it.",
        ),
    }[result.verdict]
    evidence = Evidence(
        text=f"{_count(result.n_intervention, 'test session')} compared with "
        f"{_count(result.n_baseline, 'baseline session')}, with your earlier trend removed.",
        source=source,
        ref=ref,
        value=result.effect if result.effect.value is not None else None,
    )
    return _candidate(
        "concluded",
        f"Your {name} test is finished.",
        title,
        body,
        "load",
        0.8,
        [evidence],
        ["One lifter, not blinded and not randomised. Other changes in your life could explain it too."],
        exp.lift,
        "open_experiment",
    )


def _already_tried(draft: Experiment, experiments: list[Experiment]) -> bool:
    """The same change on the same lift was recently turned down, disproved, or is already part of the plan."""
    for exp in experiments:
        settled = exp.status is ExperimentStatus.abandoned or (
            exp.result is not None and exp.result.verdict is not ExperimentVerdict.inconclusive
        )
        if (
            settled
            and exp.lift is draft.lift
            and exp.intervention.label == draft.intervention.label
            and (draft.created_at - exp.created_at).days <= WINDOW_DAYS
        ):
            return True
    return False


# ---------- your filmed sets ----------
def _latest_filmed(analyses: list[SetAnalysis], now: datetime) -> dict[Lift, SetAnalysis]:
    latest: dict[Lift, SetAnalysis] = {}
    for a in sorted(analyses, key=lambda a: a.created_at):
        if (now - a.created_at).days <= RECENT_DAYS:
            latest[a.lift] = a
    return latest


def _from_analyses(
    latest: dict[Lift, SetAnalysis],
    progress: dict[Lift, LiftProgress],
    templates: list[ExerciseTemplate],
    experiments: list[Experiment],
    now: datetime,
    may_test: bool,
    units: UnitSystem,
) -> list[_Candidate]:
    out = []
    for lift, a in latest.items():
        name, ref = LIFT_NAME[lift], f"analysis:{a.id}"
        blocking = next((i for i in a.issues if i.severity == "blocking"), None)
        if blocking:
            out.append(
                _candidate(
                    "refilm",
                    f"Your last {name} video could not be measured.",
                    f"Film your {name} again",
                    blocking.message,
                    "film",
                    0.9,
                    [Evidence(text="Nothing could be measured in this video.", source="video", ref=ref)],
                    ["Nothing was concluded from that video."],
                    lift,
                    "open_film",
                )
            )
            continue
        top = a.failure.hypotheses[0] if a.failure.hypotheses else None
        if top is None or top.pattern is FailurePattern.inconclusive or top.likelihood < MIN_LIKELIHOOD:
            out.append(
                _candidate(
                    "unclear",
                    f"Your last {name} video did not point to one cause.",
                    f"Film your next hard {name} set",
                    "Film from the side with the whole plate and your whole body in view. A harder set shows more.",
                    "film",
                    0.6,
                    [Evidence(text=a.failure.summary or "No single explanation stood out.", source="video", ref=ref)],
                    ["A second video can also turn out unclear."],
                    lift,
                    "open_film",
                )
            )
            continue
        if not may_test or any(e.source_analysis_id == a.id for e in experiments):
            continue
        draft = design(a, progress.get(lift), templates, now, f"draft-{a.id}", units=units)
        if draft and not _already_tried(draft, experiments):
            title = top.title.rstrip(".")
            # The first sentence on Today may not be surer than the page of the set.
            if not a.failure.settled:
                title = f"This fits best, without being settled: {title[0].lower()}{title[1:]}"
            finding = Evidence(text=f"{title}.", source="video", ref=ref)
            out.append(
                _candidate(
                    "hypothesis",
                    f"Your filmed {name} points to one thing worth testing.",
                    f"Test {_change_name(draft)} for {_count(draft.sessions_per_arm, 'session')}",
                    " ".join(filter(None, (finding.text, _dose(draft), draft.takes))),
                    "experiment",
                    top.likelihood,
                    [finding, *top.evidence[:2]],
                    [
                        (a.failure.open_because or "This is the best supported reading of one video, not a diagnosis.")
                        + " The test shows whether the change helps, not whether this reading is right.",
                        *a.failure.limits[:1],
                    ],
                    lift,
                    "open_experiment",
                    draft,
                )
            )
    return out


# ---------- your strength trends ----------
def _from_progress(
    trained: list[LiftProgress],
    templates: list[ExerciseTemplate],
    latest: dict[Lift, SetAnalysis],
    workouts: list[Workout],
    experiments: list[Experiment],
    now: datetime,
    may_test: bool,
    units: UnitSystem,
) -> list[_Candidate]:
    out = []
    today, by_id = now.date(), index_templates(templates)
    limits = ["Estimated maxes come from rep formulas, not from tested singles."]
    for p in trained:
        if (today - p.points[-1].day).days > QUIET_DAYS:
            continue
        lift, name, sure = p.lift, LIFT_NAME[p.lift], p.slope_kg_per_week.confidence
        trend = Evidence(
            text=p.verdict_reason,
            source="hevy",
            ref=f"workout:{p.points[-1].workout_id}",
            value=p.slope_kg_per_week if p.slope_kg_per_week.value is not None else p.current_e1rm,
        )
        if p.verdict is TrendVerdict.declining:
            out.append(
                _candidate(
                    "declining",
                    f"Your estimated {name} max has been falling.",
                    f"Take one lighter {name} week",
                    "Keep the same exercises, cut the working sets by about a third and leave three reps in reserve. "
                    "Then see whether the next two sessions rebound.",
                    "deload",
                    max(0.5, sure),
                    [trend],
                    [*limits, "The log cannot show why it is falling. Sleep, food and stress are not in it."],
                    lift,
                )
            )
        elif p.verdict is TrendVerdict.flat and may_test:
            draft = design(None, p, templates, now, f"draft-{lift}-{today}", units=units)
            if draft and not _already_tried(draft, experiments):
                out.append(
                    _candidate(
                        "stall",
                        f"Your estimated {name} max shows no clear change.",
                        f"Test {_change_name(draft)} for {_count(draft.sessions_per_arm, 'session')}",
                        " ".join(filter(None, (_dose(draft), draft.takes))),
                        "experiment",
                        max(0.5, sure),
                        [trend],
                        [*limits, "A slow gain can hide in normal scatter, and the log cannot show the cause."],
                        lift,
                        "open_experiment",
                        draft,
                    )
                )
        elif p.verdict is TrendVerdict.improving:
            out.append(
                _candidate(
                    "keep_going",
                    f"Your estimated {name} max is rising.",
                    f"Keep your {name} plan as it is",
                    "What you are doing works. Changing something now would cost you a plan that is paying off.",
                    "load",
                    max(0.5, sure),
                    [trend],
                    limits,
                    lift,
                )
            )

        misses = [
            w
            for w in workouts
            if (today - _day(w)).days <= RECENT_DAYS
            for e in w.exercises
            if exercise_lift(e, by_id) is lift
            for s in e.sets
            if is_missed(s)
        ]
        filmed = latest.get(lift)
        if len(misses) >= 2 and (filmed is None or filmed.created_at.date() < _day(misses[-1])):
            sessions = list({w.id: w for w in misses}.values())[-3:]
            out.append(
                _candidate(
                    "missed",
                    f"You logged {len(misses)} missed or failed {name} sets in the last {RECENT_DAYS} days.",
                    f"Film your next heavy {name}",
                    "Until you know why, stop a set when the next rep is in doubt. Pick a weight you expect to finish. "
                    "One side-on video of it can show where the bar slows down, which the log cannot.",
                    "film",
                    0.8,
                    [
                        Evidence(
                            text=f"Set missed or taken to failure on {_date(_day(w))}.",
                            source="hevy",
                            ref=f"workout:{w.id}",
                        )
                        for w in sessions
                    ],
                    ["Hevy marks planned sets to failure and real misses the same way."],
                    lift,
                    "open_film",
                )
            )
        elif (
            filmed is None
            and (not latest or p.verdict is not TrendVerdict.improving)
        ):
            out.append(
                _candidate(
                    "film",
                    "Your log shows the load, not how the bar moved.",
                    f"Film your next top {name} set",
                    "One side-on video adds bar speed and the point where the rep slows. The video stays on your "
                    "phone.",
                    "film",
                    0.6,
                    [trend],
                    ["One video describes that one set."],
                    lift,
                    "open_film",
                )
            )
    return out


# ---------- your training as a whole ----------
def _working_sets(workout: Workout) -> list[LoggedSet]:
    return [s for e in workout.exercises for s in e.sets if s.type is not SetType.warmup and s.reps]


def _from_load(workouts: list[Workout], today: date, lift: Lift | None, testing: bool) -> list[_Candidate]:
    """A long break or a sudden jump in working sets, over all exercises. ``workouts`` is oldest first."""
    if not workouts:
        return []
    breaks = [
        ((_day(b) - _day(a)).days, a)
        for a, b in pairwise(workouts)
        if (today - _day(b)).days < 7
    ]
    off, before = max([*breaks, ((today - _day(workouts[-1])).days, workouts[-1])], key=lambda b: b[0])
    gaps = [(_day(b) - _day(a)).days for a, b in pairwise(workouts)][-USUAL_GAPS:]
    if off >= max(LAYOFF_DAYS, 2 * median(gaps) if gaps else 0):
        test = ""
        if testing and off > MAX_GAP_DAYS:
            test = " A break this long spoils the test you were running, so start it again once you are back to normal."
        elif testing:
            test = " Leave the test you were running until then."
        share = next(percent for days, percent in RESTART if off >= days)
        return [
            _candidate(
                "layoff",
                f"You are coming back from {off} days off.",
                "Ease back in this week",
                f"Start at about {share}% of your old working weights and stop with three reps in reserve. Add load "
                f"once two sessions feel normal.{test}",
                "load",
                0.9,
                [
                    Evidence(
                        text=f"Last workout before the break: {_date(_day(before))}.",
                        source="hevy",
                        ref=f"workout:{before.id}",
                    )
                ],
                [
                    "Workouts you did not log in Hevy are invisible here.",
                    "The starting percentage is a cautious convention, not a measurement of you.",
                ],
                lift,
            )
        ]
    weeks = [0] * 5
    for w in workouts:
        if (age := (today - _day(w)).days) < 35:
            weeks[age // 7] += len(_working_sets(w))
    usual = sum(weeks[1:]) / 4
    if (
        weeks[0] < SPIKE_MIN_SETS
        or sum(n > 0 for n in weeks[1:]) < SPIKE_ACTIVE_WEEKS
        or weeks[0] < SPIKE_RATIO * usual
    ):
        return []
    return [
        _candidate(
            "spike",
            "You trained much more than usual this week.",
            "Hold your volume steady this week",
            f"You did {weeks[0]} working sets in the last 7 days. Your usual week has about {usual:.0f}. Do no "
            "more than this, and go back towards your usual week if your next session feels worse.",
            "load",
            0.75,
            [
                Evidence(
                    text=f"{weeks[0]} working sets in 7 days, against {usual:.0f} a week in the four weeks before.",
                    source="hevy",
                    ref=f"workout:{workouts[-1].id}",
                )
            ],
            ["Set counts ignore how hard each set was. This is a pacing note, not an injury prediction."],
            lift,
        )
    ]


def _from_other_exercises(workouts: list[Workout], templates: list[ExerciseTemplate], today: date) -> list[_Candidate]:
    """For people who train without the three barbell lifts: the same trend analysis on their most logged exercise."""
    recent = [w for w in workouts if (today - _day(w)).days <= WINDOW_DAYS]
    counts = Counter(e.template_id for w in recent for e in w.exercises if any(s.weight_kg and s.reps for s in e.sets))
    titles = {e.template_id: e.title for w in recent for e in w.exercises} | {t.id: t.title for t in templates}
    for template_id, _ in counts.most_common(5):
        points = exercise_points(workouts, template_id)
        trend = fit_trend(points, today)
        if trend.verdict is TrendVerdict.not_enough_data:
            continue
        name = titles[template_id]
        name = name if len(name) <= 36 else name[:35].rstrip() + "…"
        headline, title, advice, kind = {
            TrendVerdict.improving: (
                f"{name} is going up.",
                f"Keep going on {name}",
                "What you are doing works. Add load when you reach the top of your rep range.",
                "load",
            ),
            TrendVerdict.flat: (
                f"{name} shows no clear change.",
                f"Change one thing on {name}",
                "Add one set, or take your sets a rep closer to failure. Pick one and hold it for four weeks.",
                "load",
            ),
            TrendVerdict.declining: (
                f"{name} has been going down.",
                f"Lighten {name} for a week",
                "Do one lighter week on it, then check whether the next two sessions rebound.",
                "deload",
            ),
        }[trend.verdict]
        return [
            _candidate(
                "accessory_stall" if trend.verdict is TrendVerdict.flat else "accessory",
                headline,
                title,
                advice,
                kind,
                max(0.5, trend.slope.confidence),
                [Evidence(text=trend.reason, source="hevy", ref=f"workout:{points[-1].workout_id}", value=trend.slope)],
                [
                    "Machine and cable weights only compare with themselves.",
                    "Filming and tests cover the barbell squat, bench press and deadlift only.",
                ],
            )
        ]
    return []


def _from_logging(
    workouts: list[Workout], trained: list[LiftProgress], today: date, lift: Lift | None
) -> list[_Candidate]:
    """Share of recent top sets with an RPE: the barbell lifts if there are any, otherwise every weighted exercise."""
    since = today - timedelta(days=RECENT_DAYS)
    rated = [pt.rpe is not None for p in trained for pt in p.points if pt.day >= since]
    recent = [w for w in workouts if _day(w) >= since]
    if not trained:
        for w in recent:
            for e in w.exercises:
                weighted = [s for s in e.sets if s.type is not SetType.warmup and s.weight_kg and s.reps]
                if weighted:
                    rated.append(max(weighted, key=lambda s: s.weight_kg).rpe is not None)
    if len(rated) < RPE_MIN_SETS or sum(rated) / len(rated) >= RPE_SHARE:
        return []
    return [
        _candidate(
            "log_rpe",
            "Your top sets are missing one number.",
            "Log RPE on your top sets",
            "Without RPE, a set of five with three reps left looks the same as one with none left. Rating only your "
            "top set of each exercise makes your max estimates tighter.",
            "log_better",
            0.8,
            [
                Evidence(
                    text=f"{sum(rated)} of your last {len(rated)} top sets {'has' if sum(rated) == 1 else 'have'} an "
                    "RPE.",
                    source="hevy",
                    ref=f"workout:{recent[-1].id}",
                )
            ],
            ["RPE is a judgement. It gets more reliable with practice."],
            lift,
        )
    ]


def _first_step(log: list[Workout], analyses: list[SetAnalysis]) -> _Candidate:
    if not log and not analyses:
        return _candidate(
            "first_step",
            "There is no training history to read yet.",
            "Film one squat, bench press or deadlift set",
            "One side-on video already gives you bar path and bar speed. The video stays on your phone.",
            "film",
            0.9,
            [],
            ["Trends need at least four logged sessions over three weeks."],
            action="open_film",
        )
    evidence = (
        [Evidence(text=f"{_count(len(log), 'workout')} logged so far.", source="hevy", ref=f"workout:{log[-1].id}")]
        if log
        else []
    )
    return _candidate(
        "first_step",
        "Your log has no exercise with enough weighted sets to follow yet."
        if log
        else "There is not enough in your log yet to say more.",
        "Log four sessions of one main exercise",
        f"Four sessions over three weeks allow a first trend. About {SESSIONS_PER_ARM} more allow a test.",
        "log_better",
        0.8,
        evidence,
        ["Any advice from this little data would be a guess."],
    )


def brief(
    workouts: list[Workout],
    templates: list[ExerciseTemplate],
    progress: Mapping[Lift, LiftProgress] | Iterable[LiftProgress],
    analyses: list[SetAnalysis],
    experiments: list[Experiment],
    now: datetime,
    *,
    units: UnitSystem = UnitSystem.metric,
) -> CoachBrief:
    """At most three recommendations, the most useful first, each pointing at the records it rests on."""
    today = now.date()
    by_lift = {p.lift: p for p in (progress.values() if isinstance(progress, Mapping) else progress)}
    log = sorted((w for w in workouts if _day(w) <= today), key=lambda w: w.start_time)
    window = (today - _day(log[0])).days + 1 if log else 0
    trained = [p for p in by_lift.values() if p.points]
    lately = max(trained, key=lambda p: p.points[-1].day).lift if trained else None
    steps = [
        f"Read {_count(len(log), 'workout')} covering {_count(window, 'day')}."
        if log
        else "Looked for workouts in your log and found none."
    ]

    # What an AI app suggested waits in Coach under the app's name. Here we give only our own advice.
    experiments = [e for e in experiments if not (e.suggested_by and e.status is ExperimentStatus.proposed)]
    experiments = [observe(e, log, analyses, templates) if e.status in ACTIVE else e for e in experiments]
    active = sum(e.status in ACTIVE for e in experiments)
    known = {f"workout:{w.id}" for w in log} | {f"analysis:{a.id}" for a in analyses}
    falling = {p.lift for p in trained if p.verdict is TrendVerdict.declining}
    candidates = _from_experiments(experiments, known, falling, today)
    steps.append(
        f"Checked your tests: {active} running, {len(experiments) - active} not running."
        if experiments
        else "Checked your tests: you have none yet."
    )

    load = _from_load(log, today, lately, any(e.status is ExperimentStatus.running for e in experiments))
    candidates += load
    if log:
        found = {"layoff": "a long break", "spike": "a sudden jump in working sets"}
        steps.append(
            "Compared your last 7 days with the four weeks before: found "
            + (found[load[0].signal] if load else "no long break and no sudden jump")
            + "."
        )
    returning = any(c.signal == "layoff" for c in load)
    spiking = any(c.signal == "spike" for c in load)
    # One test at a time, none waiting to start, and never while getting back into training or after a jump in volume.
    pending = any(e.status in (*ACTIVE, ExperimentStatus.proposed) for e in experiments)
    may_test = not (returning or spiking or pending)

    latest = _latest_filmed(analyses, now)
    candidates += _from_analyses(latest, by_lift, templates, experiments, now, may_test, units)
    steps.append(
        f"Looked at your filmed sets: {len(analyses)} in total, using the latest per lift from the last "
        f"{RECENT_DAYS} days ({len(latest)})."
        if analyses
        else "Looked for filmed sets and found none."
    )

    candidates += _from_progress(trained, templates, latest, log, experiments, now, may_test, units)
    steps += [
        f"Estimated your {LIFT_NAME[p.lift]} trend from {_count(len(p.points), 'session')}: "
        f"{p.verdict.replace('_', ' ')}."
        for p in trained
    ]
    if log and all((today - p.points[-1].day).days > QUIET_DAYS for p in trained):
        other = _from_other_exercises(log, templates, today)
        candidates += other
        steps.append(
            "Found no recent barbell squat, bench press or deadlift, so checked your most logged exercises instead: "
            + ("one has a readable trend." if other else "none has enough sessions for a trend yet.")
        )
    if log:
        candidates += _from_logging(log, trained, today, lately)
        steps.append("Checked how many of your recent top sets have an RPE.")
    if (
        len(trained) == len(Lift)
        and not returning
        and all(
            p.verdict is not TrendVerdict.not_enough_data and (today - p.points[-1].day).days <= RECENT_DAYS
            for p in trained
        )
    ):
        candidates.append(
            _candidate(
                "meet",
                "You have recent numbers on all three lifts.",
                "Plan your nine meet attempts",
                "See which second attempts raise your total and which ones put it at risk.",
                "meet",
                0.7,
                [
                    Evidence(
                        text=f"Current {LIFT_NAME[p.lift]} estimate.",
                        source="hevy",
                        value=p.current_e1rm,
                        ref=f"workout:{p.points[-1].workout_id}",
                    )
                    for p in trained
                ],
                ["Simulated from estimated maxes, not from meet results."],
                action="open_meet",
            )
        )
    if returning:
        candidates = [c for c in candidates if c.signal in _FINE_WHILE_RETURNING]
    elif spiking:
        candidates = [c for c in candidates if c.signal not in _ADDS_WORK]
    if not candidates:
        candidates.append(_first_step(log, analyses))

    chosen: list[_Candidate] = []
    for candidate in sorted(candidates, key=lambda c: (-c.score, c.recommendation.id)):
        if len(chosen) < MAX_RECOMMENDATIONS and not any(candidate.repeats(c) for c in chosen):
            chosen.append(candidate)
    steps.append(
        f"Weighed {_count(len(candidates), 'possible recommendation')} by usefulness and support, and kept "
        f"{len(chosen)}."
    )
    return CoachBrief(
        generated_at=now,
        headline=chosen[0].headline,
        data_window_days=window,
        workouts_considered=len(log),
        steps=steps,
        recommendations=[c.recommendation.model_copy(update={"priority": i}) for i, c in enumerate(chosen, 1)],
    )
