"""What an AI may suggest: a test or a routine edit. Both wait in this app for the user.

Nothing in here writes to Hevy. A routine edit is read fresh from Hevy, stored as a proposal, and only the user's own
Apply button, which needs their browser session, sends it.
"""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Annotated, Literal

from pydantic import Field

from .. import demo
from ..contracts import (
    Experiment,
    ExperimentStatus,
    FailurePattern,
    Measure,
    Routine,
    RoutineChange,
    RoutineProposal,
    RoutineSet,
    UnitSystem,
)
from ..errors import AppError, invalid
from ..intelligence import experiments
from ..intelligence.lifts import classify, exercise_lift, is_variant_of
from ..intelligence.routine_edits import apply_changes
from ..routes.experiments import ACTIVE, store_draft
from ..routes.proposals import already_in, current_routine, propose
from .call import Call
from .facts import measure_name, pass_mark
from .figures import show
from .loads import In, Loads, Sets
from .views import CHANGE_END, QUESTION_END, EditLine, EditStored, ExperimentStored, experiment_line, set_text
from .words import checked, second_change

MAX_OPEN, MAX_OPEN_ALL = 5, 15      # undecided suggestions of each kind, per connection and per user


# ---------- tests ----------
class AddedExercise(In):
    template_id: str = Field(description="From find_exercise.")
    sets: Sets


class OtherChange(In):
    label: str = Field(description="Three to eight words, for example 'Paused squats below parallel'.")
    instruction: str = Field(description=(
        "What to do in each session, for example '3 sets of 5 at RPE 7, pause for 2 seconds'. One change only. Sets, "
        "reps, seconds, RPE, cm, degrees and a percentage of the max are fine. Loads belong in exercise.sets."))
    exercise: AddedExercise | None = Field(None, description="Only if the change adds an exercise to a Hevy routine. "
                                                             "Needs training to be shared.")


_RECORD = {     # how a session gets into the test: as a logged max or as a video
    True: "Log your sets in Hevy as usual, with RPE if you can. No filming needed.",
    False: "Film one set at the load of the original set each session, from the same angle."}
_NO_TEMPLATE = re.compile(r"[^.]*\bnone of your Hevy exercises\b[^.]*\.", re.IGNORECASE)
_NOTHING_ELSE = re.compile(r"[^.;]*\bchange nothing else\b[^.;]*[.;]?", re.IGNORECASE)


async def suggest_test(call: Call, set_id: str, why: str, change: OtherChange | None) -> ExperimentStored:
    why = checked(why, "reason", 10, 400)
    stored = await call.stored_set(set_id)
    if stored.id == demo.EXAMPLE_ID:
        raise AppError(422, "example", "Nothing was saved. The example shows a synthetic lifter, so it cannot be the "
                                       "reason to change the user's training. They film a set of their own first.")
    source = call.visible(stored)
    now, templates, progress = datetime.now(UTC), [], None
    if call.training:
        progress, templates = await call.progress(source.lift), await call.repo.templates()
    # The rule needs to know that there was a load, not which one. Nothing in the design states it.
    draft = experiments.design(source.model_copy(update={"load_kg": stored.load_kg}), progress, templates, now,
                               str(uuid.uuid4()), units=UnitSystem(call.ctx.user.units))
    if draft is None:
        raise AppError(422, "inconclusive", "Nothing was saved. There is no fair test to build from this set. That "
                                            "takes one clear cause and something to compare with: a measured video "
                                            "with the load filled in, or a logged history of the lift.")
    warnings: list[str] = []
    if change:
        draft = await _with_other_change(call, draft, change, now, warnings)
    draft = draft.model_copy(update={"suggested_reason": why})     # its words stay apart from ours
    if not call.training:           # "none of your Hevy exercises" would not be true: we did not look
        draft = draft.model_copy(update={"intervention": draft.intervention.model_copy(update={
            "instruction": _NO_TEMPLATE.sub(" Add it to your routine yourself.", draft.intervention.instruction)})})

    async with call.ctx.services.write_locks(call.ctx.user.id):
        existing = await call.repo.experiments()
        if call.training and any(e.lift is draft.lift and e.status in ACTIVE for e in existing):
            raise AppError(409, "test_running", f"Nothing was saved. A test on the {draft.lift} is already running, "
                                                "and two changes at once cannot be told apart. Finish that one first.")
        waiting = [e for e in existing if e.status is ExperimentStatus.proposed]
        suggested = [e for e in waiting if e.suggested_by]
        same = next((e for e in suggested if (e.source_analysis_id, e.question) == (stored.id, draft.question)
                     and (call.training or call.own(e))), None)     # what others suggested is not for every app
        if same is None:
            call.need_room(suggested, MAX_OPEN, MAX_OPEN_ALL, "suggested tests")
            try:
                new = await store_draft(draft, call.ctx, call.app_name, call.connection_id)
            except AppError as error:
                if error.code != "too_many":
                    raise
                raise AppError(409, "too_many", "Nothing was saved. There is no room for more tests. The user can turn "
                                                f"some down: {call.app_page}/tests") from error
        test_id = (same or new).id
    others = [e for e in waiting
              if e.lift is draft.lift and e is not same and (call.training or call.own_film_test(e))]
    if others:
        warnings.append("The user already has other tests of this lift to decide on, see already_waiting. Only one can "
                        "run at a time, so tell them which one you would start.")
    return ExperimentStored(        # from the draft: a stored one may come from an app that sees more
        test_id=test_id, question=draft.question, hypothesis=draft.hypothesis, measured_by=draft.metric_label,
        pass_mark=pass_mark(draft, call.pounds), before=draft.baseline.instruction,
        change=draft.intervention.instruction, sessions=draft.sessions_per_arm,
        takes=draft.takes or f"{draft.sessions_per_arm} sessions with the change.", warnings=warnings,
        already_waiting=[experiment_line(e) for e in others[:MAX_OPEN]] or None,
        stored=("This test was already suggested. " if same else "Suggested, not started. ")
        + f"Only the user can start it, on the Coach page: {call.coach_page}")


async def _with_other_change(call: Call, draft: Experiment, change: OtherChange, now: datetime,
                             warnings: list[str]) -> Experiment:
    """Another change in the same design: metric, pass mark, baseline and number of sessions stay the app's.

    The app's finding does not come with it. It was the reason for the app's own suggestion, not for this one.
    """
    label = checked(change.label, "label", 3, 60, kind="instruction").rstrip(".")
    instruction = checked(change.instruction, "instruction", 10, 400, kind="instruction")
    if extra := second_change(instruction):
        raise invalid(f'Nothing was saved. The instruction seems to hold a second change ("{extra}"). A test of two '
                      "changes cannot say which one worked. Keep one, and tell the user the other in the chat.")
    instruction = _NOTHING_ELSE.sub("", instruction).strip().rstrip(".")
    if not instruction:
        raise invalid('Nothing was saved. The instruction needs the change itself, for example "2 sets of 3 paused '
                      'squats after the main sets".')
    changes, cautions = [], []
    if change.exercise:
        call.need_training("Your Hevy exercises are")
        added, loads = await _added(call, draft, change.exercise, label, now)
        changes, cautions = [added], loads.cautions
        warnings += loads.warnings
    metric, higher = measure_name(draft), draft.higher_is_better
    smallest = Measure(value=draft.minimum_effect, unit=draft.unit)
    if draft.metric == "e1rm":      # as a share, because this text stays when the user changes from kg to lb
        usual = median(o.value for o in draft.observations if o.arm == "baseline")
        smallest = Measure(value=100 * draft.minimum_effect / usual, unit="%")
    return draft.model_copy(update={
        "question": f"Does this change {'raise' if higher else 'reduce'} my {metric}{QUESTION_END}{label}?",
        "hypothesis": f"An app you connected suggests this change. If it helps, your {metric} should "
                      f"{'rise' if higher else 'fall'} by at least {show(smallest)} beyond your current trend.",
        "intervention": draft.intervention.model_copy(update={
            "label": label[0].upper() + label[1:],
            "instruction": f"{instruction}{CHANGE_END}{_RECORD[draft.metric == 'e1rm']}"}),
        "changes": changes, "cautions": cautions, "evidence": [], "pattern": FailurePattern.inconclusive})


async def _added(call: Call, draft: Experiment, exercise: AddedExercise, label: str,
                 now: datetime) -> tuple[RoutineChange, Loads]:
    loads = await Loads.of(call, [exercise.template_id])
    template = loads.templates.get(exercise.template_id)
    if template is None:
        raise invalid("Nothing was saved. This exercise is not in the user's Hevy list. Use a template_id from "
                      "find_exercise.")
    since = now - timedelta(days=experiments.BASELINE_DAYS)
    if classify(template) is not draft.lift and any(
            e.template_id == template.id for w in await call.repo.workouts() if w.start_time >= since
            for e in w.exercises):
        raise invalid("Nothing was saved. The user already does this exercise, so adding it changes nothing that the "
                      "sessions before the test do not have too. Name an exercise that is new, or no exercise.")
    sets = [s.new() for s in exercise.sets]
    for new, typed in zip(sets, exercise.sets, strict=True):
        loads.check(template.id, "change.exercise", new, typed)
    return RoutineChange(
        kind="add_exercise", template_id=template.id, title=template.title, sets=sets,
        note="Second Attempt test, after your main sets.",
        rationale=f"{label}. Leaves everything else in the routine alone, so the test has one change."), loads


# ---------- routine edits ----------
class Edit(In):
    kind: Literal["add_exercise", "add_set", "update_set", "remove_set", "set_note"]
    template_id: str = Field(description="For add_exercise the new exercise, from find_exercise. Otherwise that of the "
                                         "exercise at exercise_index, from get_routine: a check that it is the one "
                                         "you mean.")
    exercise_index: Annotated[int, Field(ge=0, le=200)] | None = Field(
        None, description="From get_routine, 0 is the first. Leave out for add_exercise to add at the end.")
    set_index: Annotated[int, Field(ge=0, le=200)] | None = Field(
        None, description="0 is the first set. Needed for update_set and remove_set. add_set without it adds last.")
    sets: Sets | None = Field(None, description="add_exercise and add_set: the new sets. update_set: exactly one, "
                                                "with only what changes.")
    note: str | None = Field(None, description=(
        "set_note: a line added below the user's own notes for the exercise. What to do: sets, reps, seconds and RPE "
        "are fine, no loads, percentages or speeds."))
    why: str = Field(description="One sentence for the user, in words. Only counts such as 'rep 4' or 'RPE 8'.")


def _change(edit: Edit, name: str, now: Routine, loads: Loads) -> RoutineChange:
    """Edits count positions in the routine as edited so far, so `now` moves along. `name` is the edit's, as in
    edits[0]: what an exercise is called was typed by somebody, so it does not go into a message of ours."""
    why = checked(edit.why, "reason of an edit", 3, 200)

    def fresh() -> list[RoutineSet]:
        sets = [s.new() for s in edit.sets]
        for new, typed in zip(sets, edit.sets, strict=True):
            loads.check(edit.template_id, name, new, typed)
        return sets
    if edit.kind == "add_exercise":
        if not edit.sets:
            raise invalid("Nothing was saved. add_exercise needs sets.")
        template = loads.templates.get(edit.template_id)
        if template is None:
            raise invalid("Nothing was saved. This exercise is not in the user's Hevy list. Use a template_id from "
                          "find_exercise.")
        if any(e.template_id == edit.template_id for e in now.exercises):
            loads.warnings.append(f"The routine already has the exercise in {name}, so it would be there twice. For "
                                  "more sets of it use add_set. The user is told.")
        return RoutineChange(kind=edit.kind, exercise_index=edit.exercise_index, template_id=edit.template_id,
                             title=template.title, sets=fresh(), rationale=why)
    at = edit.exercise_index
    if at is None or at >= len(now.exercises):
        raise invalid(f"Nothing was saved. {edit.kind} needs an exercise_index from 0 to {len(now.exercises) - 1}.")
    exercise = now.exercises[at]
    if exercise.template_id != edit.template_id:
        raise invalid(f"Nothing was saved. Exercise {at} is now another one than {name} names. Call get_routine again "
                      "and check the positions.")
    base = {"kind": edit.kind, "exercise_index": at, "title": exercise.title, "rationale": why}
    if edit.kind == "set_note":
        if edit.note is None:
            raise invalid("Nothing was saved. set_note needs a note.")
        return RoutineChange(**base, note=checked(edit.note, "exercise note", 3, 300, kind="dose", one_line=False))
    if edit.kind == "add_set":
        if not edit.sets:
            raise invalid("Nothing was saved. add_set needs sets.")
        if edit.set_index is not None and edit.set_index > len(exercise.sets):
            raise invalid(f"Nothing was saved. In {name}, set_index can be 0 to {len(exercise.sets)}.")
        return RoutineChange(**base, set_index=edit.set_index, sets=fresh())
    if edit.set_index is None or edit.set_index >= len(exercise.sets):
        raise invalid(f"Nothing was saved. {edit.kind} needs a set_index from 0 to {len(exercise.sets) - 1} in {name}.")
    if edit.kind == "remove_set":
        if len(exercise.sets) == 1:
            raise invalid(f"Nothing was saved. {name} would leave the exercise without sets.")
        return RoutineChange(**base, set_index=edit.set_index)
    if not edit.sets or len(edit.sets) != 1:
        raise invalid("Nothing was saved. update_set needs exactly one entry in sets.")
    old = exercise.sets[edit.set_index]
    new = edit.sets[0].over(old)
    loads.check(edit.template_id, name, new, edit.sets[0], old)
    return RoutineChange(**base, set_index=edit.set_index, set=new)


def _step(now: Routine, change: RoutineChange, name: str) -> Routine:
    try:
        return apply_changes(now, [change])
    except ValueError as error:         # its text can hold the name of an exercise
        raise invalid(f"Nothing was saved. The position in {name} is outside this routine.") from error


def _in_words(p: RoutineProposal, pounds: bool) -> list[EditLine]:
    """Before and after of every exercise that changed. Exercises can only be added, never moved or removed."""
    def sets(items: list[RoutineSet]) -> str:
        return "; ".join(f"{i}. {set_text(s, pounds)}" for i, s in enumerate(items, 1))
    was = list(p.before.exercises)
    old: list[int | None] = list(range(len(was)))
    for change in p.changes:
        if change.kind == "add_exercise":
            old.insert(len(old) if change.exercise_index is None else change.exercise_index, None)
    lines = []
    for at, (origin, after) in enumerate(zip(old, p.after.exercises, strict=True), 1):
        before = was[origin] if origin is not None else None
        if before == after:
            continue
        added = (after.notes or "").removeprefix((before.notes if before else None) or "").strip()
        lines.append(EditLine(
            exercise=after.title, sets_before=sets(before.sets) if before else "Not in the routine",
            sets_after=sets(after.sets), new_note=added or None, place=at,
            after_exercise=p.after.exercises[at - 2].title if at > 1 else None))
    return lines


async def _linked_test(call: Call, test_id: str, routine: Routine, loads: Loads) -> Experiment:
    test = await call.experiment(test_id)
    if test.status not in (ExperimentStatus.proposed, ExperimentStatus.running):
        raise invalid(f"Nothing was saved. This test is {test.status.value.replace('_', ' ')}, so an edit can no "
                      "longer belong to it. Leave test_id out, or name one that is proposed or running.")
    lifts = {exercise_lift(e, loads.templates) for e in routine.exercises}
    lifts |= {is_variant_of(t) for e in routine.exercises if (t := loads.templates.get(e.template_id))}
    if test.lift not in lifts:
        raise invalid(f"Nothing was saved. This test is about the {experiments.LIFT_NAME[test.lift]}, which is not in "
                      "this routine. Leave test_id out, or name a test of a lift in it.")
    return test


async def suggest_routine_change(call: Call, routine_id: str, edits: list[Edit], reason: str,
                                 test_id: str | None) -> EditStored:
    call.need_training("Routines are")
    reason = checked(reason, "reason", 10, 600, one_line=False)
    async with call.ctx.services.write_locks(call.ctx.user.id):
        waiting = [p for p in await call.repo.proposals() if p.suggested_by and p.status == "pending"]
        try:
            before = await current_routine(routine_id, call.ctx)
        except AppError as error:
            if error.code == "not_found":
                raise AppError(404, "not_found", "There is no routine with this id. Call list_routines for the ids."
                               ) from error
            raise
        loads = await Loads.of(call, [e.template_id for e in edits], before)
        now, changes = before, []
        for i, edit in enumerate(edits):
            changes.append(_change(edit, f"edits[{i}]", now, loads))
            now = _step(now, changes[-1], f"edits[{i}]")
        test = await _linked_test(call, test_id, now, loads) if test_id else None
        if already_in(before, changes, test):
            raise AppError(409, "already_there", "Nothing was saved. The user has put the exercise of this test into "
                                                 "this routine already, and it is still there. To change its sets, "
                                                 "read the routine and use update_set.")
        same = next((p for p in waiting if p.before == before and p.after.exercises == now.exercises
                     and p.experiment_id == (test.id if test else None)), None)
        if same is None:
            call.need_room(waiting, MAX_OPEN, MAX_OPEN_ALL, "suggested edits")
        saved = same or await propose(before, changes, reason, call.ctx, test, call.app_name, call.connection_id,
                                      loads.cautions)
    return EditStored(
        proposal_id=saved.id, routine=saved.routine_title, edits=_in_words(saved, call.pounds), warnings=loads.warnings,
        linked_test=experiment_line(test) if test else None,
        stored=("This edit was already suggested. " if same else "")
        + "Nothing has been written to Hevy. The user sees before and after under \"Waiting for your decision\" on the "
          f"Coach page and has to press Apply there: {call.coach_page}")
