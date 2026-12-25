"""The call: before a set, the lifter, the app and the lifter's own AI each say how likely it is. The log decides.

What settles a call (``settle``)
- Only a workout that began after the call was made, within 21 days. Hevy stores when a workout began, not when a set
  was done, so a call made during a workout is void if that workout has the answer: nothing shows which came first.
- Warm-ups and drop sets never count. The first workout with an answer decides, and later ones change nothing.
- Made: any set at that weight with at least that many reps. One good set is enough when there are several.
- Made: the same with more weight on the bar, because that proves it. A miss with more weight proves nothing.
- Missed: sets at that weight, all of them with fewer reps. A set that stopped short although its RPE says the missing
  reps were there was a change of plan, not a miss, and decides nothing.
- Missed: the heaviest set of the day was lighter, was marked as failed and still had fewer reps. That proves it too.
- Void, and not scored: nothing of the above within 21 days, or the lifter dropped the call before a workout with the
  answer began.
The outcome is worked out from the log on every read, so a set corrected in Hevy corrects the call as well.

What nobody can do
- See a number early. The lifter sees none before giving their own. On a call dropped before that, all numbers stay
  hidden for good. It is not scored either, and it is deleted once its 21 days are over.
- Change a number. Calling a set again within the 21 days opens the dropped call again, with every number in it
  (``to_reopen``). The same set means the same lift and reps, and a load that is closer than the smallest usual step
  on a bar, so nobody gets another try with 161 kg instead of 160. A change of plan is at least such a step. A slip
  in typing can be put right as long as the lifter has not given a number for it. Once the set was done in the
  meantime, calling it again is a new question and a new call.
- Give a number after the fact. A call that a workout has settled takes no more numbers, not even when that workout is
  later deleted or changed in Hevy (``closed_at``).
Guessing the app's number is allowed. It follows from the estimated max, which the app shows openly, so a call for a
nearby load tells the lifter nothing new. The rule is that a number once given stays, not that it was a surprise.

Scoring is the Brier score: the squared gap between the chance given and what happened. Nobody can improve it by giving
another number than the one they believe. People read its square root in points, where 0 is perfect.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import combinations, product

import numpy as np

from second_attempt.contracts import (
    Call,
    CallDuel,
    Caller,
    CallGuess,
    CallReplay,
    Contract,
    ExerciseTemplate,
    Lift,
    LiftProgress,
    LoggedSet,
    Measure,
    RecentTopSet,
    ReplayBin,
    ReplayedSet,
    SetType,
    Workout,
)

from .lifts import exercise_lift, index_templates
from .meet import ATTEMPT_SIGMA, PLATFORM_SIGMA, Strength, meet_day_strength
from .progress import MIN_SESSIONS, STALE_DAYS, WINDOW_DAYS, lift_progress
from .strength import MAX_REPS, SIGMA_PER_REP, formula, is_missed

DAYS_TO_SETTLE = 21
SAME_KG = 0.25              # covers a load typed in whole pounds against one stored in kilograms
NEXT_LOAD_KG = 2.25         # the smallest usual steps are 2.5 kg and 5 lb (2.27 kg); anything closer is the same plan
ENOUGH_CALLS = 5            # shared settled calls before two callers are compared at all
LUCK = 0.05                 # one caller is named closer only if luck would give such a gap less often than this
RECENT_DAYS = 42
RECENT_SETS = 3             # per lift
HEAVY = 0.9                 # share of the estimated max: about RPE 7. Lighter sets are made anyway and say nothing
MEMORY_DAYS = 365           # older training says nothing about this week, and without it a long log replays quickly
MAX_REPLAYED = 120          # sessions; keeps the replay of a long log to a few seconds
ENOUGH_REPLAYED = 20        # sets before the replay says how good the calls were
FEW_MISSES = 5
BINS = ((0.0, 0.5), (0.5, 0.75), (0.75, 0.9), (0.9, 1.0))

YOU, APP = Caller(by="you"), Caller(by="app")

NO_RPE = ("Most of your recent sets have no RPE, so the app has to guess how much you had left. Its number is often "
          "too low then.")
HEAVIER = "You did it with more weight on the bar, so it counts as made."
LIGHTER = "You missed it with less weight on the bar, so it counts as missed."
TOO_LATE = ("The workout with this set had already begun when the call was made. Hevy does not say when a set was "
            "done, so the call cannot count.")
DROPPED = "You dropped this call. It is not scored."
EXPIRED = f"No set in your log settled it within {DAYS_TO_SETTLE} days. It is not scored."
REOPENED = ("You called this set before, so that call is open again and its numbers stand. A load less than one small "
            "plate step away counts as the same set.")
UNSETTLED = ("A workout had settled this call and has since been changed or deleted in Hevy. The numbers stand, and no "
             "new ones are taken.")
NOTHING_TO_CALL = (
    f"The app can call a barbell squat, bench press or deadlift once your log has {MIN_SESSIONS} workouts with it in "
    f"the last {WINDOW_DAYS // 7} weeks, the newest no more than {STALE_DAYS // 7} weeks old. It has that for none of "
    "the three.")
SYNC_FIRST = f"The {DAYS_TO_SETTLE} days are over. Sync with Hevy to see whether a workout settled it."


class CallRecord(Contract):
    """A call as it is stored, with every number in it. Only ``view`` decides what may leave the server."""
    id: str
    created_at: datetime
    lift: Lift
    weight_kg: float
    reps: int
    guesses: list[CallGuess] = []
    app_declines: str | None = None
    dropped_at: datetime | None = None
    pauses: list[tuple[datetime, datetime]] = []      # from a drop until the same set was called again
    closed_at: datetime | None = None                 # when we first saw that a workout had settled it
    is_demo: bool = False

    @property
    def open_until(self) -> datetime:
        return self.created_at + timedelta(days=DAYS_TO_SETTLE)

    def guess_of(self, caller: Caller) -> CallGuess | None:
        return next((g for g in self.guesses if caller_key(g.caller) == caller_key(caller)), None)

    @property
    def is_spent(self) -> bool:
        """Dropped before the lifter gave a number: never shown and never scored."""
        return self.dropped_at is not None and self.guess_of(YOU) is None


def caller_key(caller: Caller) -> tuple[str, str]:
    """Who gave a number. An AI app chooses its own name and can change it, so the name decides nothing."""
    return caller.by, caller.id or caller.name or ""


# ---------- the app's own number ----------
@dataclass(frozen=True)
class Forecast:
    p_make: float
    estimate: Measure
    needs_kg: float
    caution: str | None = None


def chance(p: float) -> float:
    """Whole percents, and never certain: one surprise would otherwise cost more than all other calls together."""
    return min(0.99, max(0.01, round(p, 2)))


def gym_strength(progress: LiftProgress, reps: int) -> Strength | None:
    """The meet planner's strength without its discount for judges and commands. A call is about a set in the gym.

    The estimate already carries the error of the rep formula for the reps this lifter usually does. A call for more
    reps than that leans harder on the formula, so it gets the extra error.
    """
    platform = meet_day_strength(progress)
    if platform is None:
        return None
    usual = float(np.median([p.reps for p in progress.points[-8:]])) if progress.points else 1.0
    extra = SIGMA_PER_REP * max(0.0, reps - usual)
    relative = math.sqrt((platform.sd / platform.mean) ** 2 - PLATFORM_SIGMA**2 + extra**2)
    mean = progress.current_e1rm.value
    return Strength(mean, mean * relative, mean * ATTEMPT_SIGMA)


def _too_little(progress: LiftProgress, today: date) -> str | None:
    """Why the app has no number for this lift, whatever the set."""
    if not progress.points or meet_day_strength(progress) is None:
        return "The app cannot call this. Your last year has no working set of this lift to estimate a max from."
    idle = (today - progress.points[-1].day).days
    if idle > STALE_DAYS:
        return f"The app cannot call this. Your last session of this lift was {idle} days ago."
    lately = sum((today - p.day).days <= WINDOW_DAYS for p in progress.points)
    if lately < MIN_SESSIONS:
        return (f"The app cannot call this yet. It needs {MIN_SESSIONS} sessions of this lift in the last "
                f"{WINDOW_DAYS // 7} weeks, and your log has {lately}.")
    return None


def _last_year(workouts: list[Workout], today: date) -> list[Workout]:
    return [w for w in workouts if (today - w.start_time.date()).days <= MEMORY_DAYS]


def no_number(workouts: list[Workout], templates: list[ExerciseTemplate], today: date) -> dict[Lift, str]:
    """The lifts a call would leave without the app's number. The same rule as in ``forecast``, known beforehand."""
    recent = _last_year(workouts, today)
    found = {lift: _too_little(lift_progress(recent, templates, lift, today), today) for lift in Lift}
    return {lift: reason for lift, reason in found.items() if reason}


def forecast(workouts: list[Workout], templates: list[ExerciseTemplate], lift: Lift, weight_kg: float, reps: int,
             today: date) -> Forecast | str:
    """The app's chance from everything logged up to today, or the reason why it takes no part."""
    if reps > MAX_REPS:
        return f"The app does not call sets above {MAX_REPS} reps. They say too little about strength."
    progress = lift_progress(_last_year(workouts, today), templates, lift, today)
    if reason := _too_little(progress, today):
        return reason
    strength, needs = gym_strength(progress, reps), formula(weight_kg, reps)
    unrated = sum(p.rpe is None for p in progress.points[-8:]) > len(progress.points[-8:]) / 2
    return Forecast(chance(strength.p_make(needs)), progress.current_e1rm, needs, NO_RPE if unrated else None)


# ---------- what the log says ----------
@dataclass(frozen=True)
class Session:
    """The working sets of one lift in one workout, in the order they were logged."""
    workout_id: str
    start: datetime
    end: datetime
    sets: list[LoggedSet]

    @property
    def top_kg(self) -> float:
        return max(s.weight_kg for s in self.sets)

    def at(self, weight_kg: float) -> list[LoggedSet]:
        return [s for s in self.sets if abs(s.weight_kg - weight_kg) <= SAME_KG]


def lift_sessions(workouts: Iterable[Workout], templates: Iterable[ExerciseTemplate], lift: Lift) -> list[Session]:
    """Oldest first."""
    by_id, out = index_templates(templates), []
    for w in workouts:
        sets = [s for e in w.exercises if exercise_lift(e, by_id) is lift for s in e.sets
                if s.type not in (SetType.warmup, SetType.dropset) and s.weight_kg and s.weight_kg > 0
                and s.reps is not None]
        if sets:
            out.append(Session(w.id, w.start_time, w.end_time or w.start_time, sets))
    return sorted(out, key=lambda s: (s.start, s.workout_id))


def _stopped_by_choice(logged: LoggedSet, reps: int) -> bool:
    return (logged.type is SetType.normal and bool(logged.reps) and logged.rpe is not None
            and logged.reps + 10 - logged.rpe >= reps)


def answer(session: Session, weight_kg: float, reps: int) -> tuple[bool, LoggedSet, str | None] | None:
    """Made or missed, the set that shows it, and a note when that is not plain. None when this session cannot tell."""
    at = session.at(weight_kg)
    for logged in at:
        if logged.reps >= reps:
            return True, logged, None
    for logged in session.sets:
        if logged.weight_kg > weight_kg and logged.reps >= reps:
            return True, logged, HEAVIER
    short = [s for s in at if not _stopped_by_choice(s, reps)]
    if short:
        return False, max(short, key=lambda s: s.reps), None
    top = session.at(session.top_kg)
    if session.top_kg < weight_kg - SAME_KG and any(map(is_missed, top)) and all(s.reps < reps for s in top):
        return False, next(filter(is_missed, top)), LIGHTER
    return None


@dataclass(frozen=True)
class Verdict:
    status: str                         # open | made | missed | void
    note: str | None = None
    session: Session | None = None
    decided_by: LoggedSet | None = None


def settle(call: CallRecord, sessions: list[Session], now: datetime, synced_at: datetime | None) -> Verdict:
    """``sessions`` are those of the lift, oldest first. ``synced_at`` is how far the log is known to be complete."""
    if call.is_spent:
        return Verdict("void", DROPPED)
    closes = min(call.open_until, call.dropped_at or call.open_until)
    shut = [(datetime.min.replace(tzinfo=call.created_at.tzinfo), call.created_at), *call.pauses]
    for session in sessions:
        if session.start > closes:
            break
        # Set when the workout began while there was no open call: when the lifter called the set (again).
        opened = next((back for off, back in shut if off < session.start <= back), None)
        if opened and session.end < opened:
            continue
        found = answer(session, call.weight_kg, call.reps)
        if found is None:
            continue
        if opened:
            return Verdict("void", TOO_LATE)
        made, logged, note = found
        return Verdict("made" if made else "missed", note, session, logged)
    if call.dropped_at:
        return Verdict("void", DROPPED)
    if now <= call.open_until:
        return Verdict("open", UNSETTLED if call.closed_at else REOPENED if call.pauses else None)
    if synced_at is None or synced_at < call.open_until:
        return Verdict("open", SYNC_FIRST)
    return Verdict("void", EXPIRED)


def takes_numbers(call: CallRecord, verdict: Verdict, now: datetime) -> bool:
    return verdict.status == "open" and now <= call.open_until and call.closed_at is None


def is_near(call: CallRecord, lift: Lift, weight_kg: float, reps: int) -> bool:
    return call.lift is lift and call.reps == reps and abs(call.weight_kg - weight_kg) < NEXT_LOAD_KG


def to_reopen(dropped: Iterable[CallRecord], lift: Lift, weight_kg: float, reps: int, sessions: list[Session],
              now: datetime) -> CallRecord | None:
    """The dropped call that calling this set would repeat, or None when it is a new question."""
    def repeats(call: CallRecord) -> bool:
        if not call.dropped_at or now > call.open_until or not is_near(call, lift, weight_kg, reps):
            return False
        if call.guess_of(YOU) is None and abs(call.weight_kg - weight_kg) > SAME_KG:
            return False
        done_since = any(s.start > call.dropped_at and answer(s, call.weight_kg, reps) for s in sessions)
        return not done_since and settle(call, sessions, now, None).session is None
    # One with the lifter's number comes first, or a second call without one would be a way around it.
    return min(filter(repeats, dropped), default=None, key=lambda c: (
        c.guess_of(YOU) is None, abs(c.weight_kg - weight_kg), now - c.dropped_at))


def view(call: CallRecord, verdict: Verdict, now: datetime) -> Call:
    """What the lifter may see. No number shows before the lifter has given their own, or a workout has settled it."""
    begun = verdict.session.start if verdict.session else None
    order = {"you": 0, "app": 1, "ai": 2}
    guesses = [g.model_copy(update={"counts": begun is None or g.given_at < begun})
               for g in sorted(call.guesses, key=lambda g: (order[g.caller.by], g.given_at))]
    yours = call.guess_of(YOU)
    hidden = call.is_spent or (yours is None and verdict.status == "open" and call.closed_at is None)
    return Call(
        id=call.id, created_at=call.created_at, lift=call.lift, weight_kg=call.weight_kg, reps=call.reps,
        status=verdict.status, needs_your_number=yours is None and takes_numbers(call, verdict, now),
        called=[g.caller for g in guesses], guesses=[] if hidden else guesses,
        app_declines=call.app_declines, closest=_closest(guesses, verdict.status), note=verdict.note,
        workout_id=verdict.session.workout_id if verdict.session else None, settled_on=begun,
        settled_set=verdict.decided_by, open_until=call.open_until, is_demo=call.is_demo)


def tell_apart(calls: list[Call]) -> list[Call]:
    """Newest first. An app goes by its newest name, and apps that share one are numbered."""
    labels: dict[tuple[str, str], str] = {}
    for call in calls:
        for caller in call.called:
            if caller.by == "ai":
                labels.setdefault(caller_key(caller), _name(caller))
    by_age = dict.fromkeys(caller_key(c) for call in reversed(calls) for c in call.called if c.by == "ai")
    taken = [label.casefold() for label in labels.values()]
    twins = [key for key in by_age if taken.count(labels[key].casefold()) > 1]
    for number, key in enumerate(twins, 1):
        labels[key] += f", {number}"

    def named(caller: Caller) -> Caller:
        label = labels.get(caller_key(caller))
        return caller.model_copy(update={"name": label}) if label else caller
    return [call.model_copy(update={
        "called": [named(c) for c in call.called], "closest": [named(c) for c in call.closest],
        "guesses": [g.model_copy(update={"caller": named(g.caller)}) for g in call.guesses]}) for call in calls]


# ---------- scoring ----------
def brier(p_make: float, made: bool) -> float:
    return (p_make - made) ** 2


def points_off(scores: Sequence[float]) -> float:
    return 100 * math.sqrt(sum(scores) / len(scores))


def _closest(guesses: list[CallGuess], status: str) -> list[Caller]:
    in_time = [g for g in guesses if g.counts]
    if status not in ("made", "missed") or len(in_time) < 2:
        return []
    off = {i: brier(g.p_make, status == "made") for i, g in enumerate(in_time)}
    return [in_time[i].caller for i, score in off.items() if score <= min(off.values()) + 1e-9]


def duels(calls: list[Call]) -> list[CallDuel]:
    """Every two callers on the settled calls both made in time. Comparing them on different calls would be unfair:
    one of them may only have had the easy ones."""
    scores: dict[tuple[str, str], dict[str, float]] = {}
    callers: dict[tuple[str, str], Caller] = {}
    for call in calls:
        if call.status in ("made", "missed"):
            for g in call.guesses:
                if g.counts:
                    callers.setdefault(key := caller_key(g.caller), g.caller)
                    scores.setdefault(key, {})[call.id] = brier(g.p_make, call.status == "made")
    out = []
    order = sorted(scores, key=lambda key: ({"you": 0, "app": 1, "ai": 2}[key[0]], callers[key].name or "", key))
    for a, b in combinations(order, 2):
        shared = sorted(scores[a].keys() & scores[b].keys())
        if shared:
            out.append(_duel(callers[a], callers[b], [scores[a][i] for i in shared], [scores[b][i] for i in shared]))
    return out


def _duel(a: Caller, b: Caller, scores_a: list[float], scores_b: list[float]) -> CallDuel:
    n, closer = len(scores_a), None
    if n < ENOUGH_CALLS:
        return CallDuel(a=a, b=b, calls=n, a_off=None, b_off=None, closer=None,
                        reading=f"{n} of {ENOUGH_CALLS} shared calls settled. Before that, luck decides.")
    gap = np.subtract(scores_a, scores_b)
    if luck(gap) <= LUCK:
        closer = a if gap.mean() < 0 else b
    if closer:
        verb = "are" if closer.by == "you" else "is"
        reading = f"{_name(closer)} {verb} closer, by more than luck easily explains."
    else:
        reading = "Too close to call. Luck alone could make a gap like this."
    return CallDuel(a=a, b=b, calls=n, a_off=points_off(scores_a), b_off=points_off(scores_b), closer=closer,
                    reading=reading)


def _name(caller: Caller) -> str:
    return {"you": "You", "app": "The app"}.get(caller.by) or caller.name or "Your AI"


def luck(gap: np.ndarray) -> float:
    """How often a gap this large appears if the two were equally good: swap who gave which number, call by call."""
    n = len(gap)
    signs = (np.array(list(product((-1, 1), repeat=n))) if n <= 11
             else np.random.default_rng(n).choice([-1, 1], (4000, n)))
    return float(np.mean(np.abs(signs @ gap) >= abs(gap.sum()) - 1e-12))


# ---------- starting values for a new call ----------
def recent_top_sets(workouts: list[Workout], templates: list[ExerciseTemplate], today: date) -> list[RecentTopSet]:
    """The heaviest sets the lifter lately did, newest first. Nothing here is heavier than what is in the log."""
    out = []
    for lift in Lift:
        found: dict[tuple[float, int], RecentTopSet] = {}
        for session in reversed(lift_sessions(workouts, templates, lift)):
            day = session.start.date()
            if (today - day).days > RECENT_DAYS or len(found) == RECENT_SETS:
                break
            done = [s for s in session.at(session.top_kg) if 1 <= s.reps <= MAX_REPS]
            if done:
                best = max(done, key=lambda s: s.reps)
                found.setdefault((best.weight_kg, best.reps), RecentTopSet(
                    lift=lift, weight_kg=best.weight_kg, reps=best.reps, day=day))
        out += found.values()
    return out


# ---------- the replay ----------
def asked_of(session: Session) -> tuple[float, int, bool] | None:
    """The question the heaviest set of a past session answers, as (weight, reps, made).

    Hevy stores the reps done, not the reps planned. So a set of five asks for five and was made, and a set marked as
    failed after two asks for the third rep and was missed. The best set at the top weight speaks for the session.
    """
    top = session.at(session.top_kg)
    done = max((s.reps for s in top if not is_missed(s)), default=0)
    failed = max((s.reps for s in top if is_missed(s)), default=-1)
    if failed > done or not done:
        return (session.top_kg, failed + 1, False) if failed >= 0 else None
    return session.top_kg, done, True


def replay(workouts: list[Workout], templates: list[ExerciseTemplate]) -> CallReplay:
    """Walks through the log and calls every heavy set from the sessions of earlier days only."""
    by_id = index_templates(templates)
    logs = {lift: [w.model_copy(update={"exercises": kept}) for w in workouts
                   if (kept := [e for e in w.exercises if exercise_lift(e, by_id) is lift])] for lift in Lift}
    due = [(session, lift) for lift in Lift for session in lift_sessions(logs[lift], templates, lift)]
    due.sort(key=lambda item: item[0].start, reverse=True)
    found = []
    for session, lift in due[:MAX_REPLAYED]:
        asked, day = asked_of(session), session.start.date()
        if asked is None:
            continue
        weight, reps, made = asked
        earlier = [w for w in logs[lift] if w.start_time.date() < day]
        said = forecast(earlier, templates, lift, weight, reps, day)
        if isinstance(said, Forecast) and said.needs_kg >= HEAVY * said.estimate.value:
            found.append(ReplayedSet(day=day, lift=lift, weight_kg=weight, reps=reps, p_make=said.p_make, made=made))
    return _read_replay(found, capped=len(due) > MAX_REPLAYED)


def _read_replay(found: list[ReplayedSet], capped: bool) -> CallReplay:
    n, made = len(found), sum(s.made for s in found)
    misses = [s for s in found if not s.made]
    judged = n >= ENOUGH_REPLAYED and bool(misses)
    odds = sorted((s for s in found if s.made and s.p_make < 0.5), key=lambda s: s.p_make)
    return CallReplay(
        sets=n, made=made, since=found[-1].day if found else None, capped=capped, reading=_reading(found),
        bins=_bins(found) if judged else [], misses=misses[:5], against_the_odds=odds[:3],
        limits=_replay_limits(len(misses), judged, capped))


def _reading(found: list[ReplayedSet]) -> str:
    n, made = len(found), sum(s.made for s in found)
    if not n:
        return ("There is no heavy set to replay yet. The app needs a few weeks of a barbell squat, bench press or "
                "deadlift before it can call one.")
    if n < ENOUGH_REPLAYED:
        return (f"Your log has {n} heavy {'set' if n == 1 else 'sets'} the app could have called. That is too few to "
                f"say how good its calls are.")
    if made == n:
        return (f"You made all {n} heavy sets the app could have called, so your log cannot show whether it would "
                "have seen a miss coming.")
    expected = sum(s.p_make for s in found)
    spread = math.sqrt(sum(s.p_make * (1 - s.p_make) for s in found))
    start = f"Of {n} heavy sets the app would have expected you to make about {expected:.0f}, and you made {made}."
    if abs(made - expected) <= 2 * spread:
        return f"{start} That fits."
    return f"{start} It would have been too {'careful with' if made > expected else 'sure of'} you."


def _bins(found: list[ReplayedSet]) -> list[ReplayBin]:
    out = []
    for low, high in reversed(BINS):
        row = [s for s in found if low <= s.p_make < high or s.p_make == high == 1]
        if row:
            out.append(ReplayBin(low=low, high=high, said=sum(s.p_make for s in row) / len(row), sets=len(row),
                                 made=sum(s.made for s in row)))
    return out


def _replay_limits(misses: int, judged: bool, capped: bool) -> list[str]:
    lines = [
        "Lifters rarely log a miss and choose weights they expect to make. A past log therefore makes anybody look "
        "good, and only calls made before the set are a fair test.",
        "Hevy stores the reps you did, not the reps you planned. A normal set counts as made. A set marked as failed "
        "counts as a miss of the next rep.",
        "Every number uses only the sessions before that day. Sets far below your limit are left out.",
    ]
    if judged and misses < FEW_MISSES:
        lines.insert(0, f"There {'is' if misses == 1 else 'are'} only {misses} "
                        f"{'miss' if misses == 1 else 'misses'} in here, so this says little about how well the app "
                        "sees a miss coming.")
    if capped:
        lines.append(f"Only your newest {MAX_REPLAYED} sessions were replayed.")
    return lines
