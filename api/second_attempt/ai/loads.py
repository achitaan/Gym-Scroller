"""Sets as an AI writes them, and a check that a load is one this lifter could mean."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import ExerciseTemplate, Lift, Measure, Routine, RoutineSet, SetType
from ..errors import invalid
from ..intelligence.experiments import LIFT_NAME
from ..intelligence.lifts import classify, is_variant_of
from ..intelligence.progress import WINDOW_DAYS
from ..intelligence.strength import MAX_REPS, formula
from .call import Call
from .figures import LB_KG, show

MAX_KG = 1000.0
TOO_HEAVY = 1.5             # times the heaviest set seen; pounds typed as kilograms are 2.2 times too heavy
SMALL_STEP_KG = 5.0         # from a 5 kg to a 10 kg dumbbell is one step, though it doubles
RECORD = 1.05               # a little over the estimate is an attempt at a record, which is the user's call


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetIn(In):
    """Weight in one unit only. For update_set, what is left out stays as it is."""
    reps: Annotated[int, Field(ge=1, le=100)] | None = None
    weight_kg: Annotated[float, Field(ge=0, le=MAX_KG)] | None = None
    weight_lb: Annotated[float, Field(ge=0, le=MAX_KG / LB_KG)] | None = None
    type: SetType | None = None
    duration_s: Annotated[float, Field(gt=0, le=36_000)] | None = None
    distance_m: Annotated[float, Field(gt=0, le=100_000)] | None = None

    def fields(self) -> dict[str, object]:
        if self.weight_kg is not None and self.weight_lb is not None:
            raise invalid("Nothing was saved. Give the weight in kg or in lb, not both.")
        given = self.model_dump(exclude_none=True, exclude={"weight_lb"})
        if self.weight_lb is not None:
            given["weight_kg"] = round(self.weight_lb * LB_KG, 3)
        return given

    def new(self) -> RoutineSet:
        given = self.fields()
        if not given.keys() - {"type"}:
            raise invalid("Nothing was saved. Every new set needs reps, a weight, a time or a distance.")
        return RoutineSet(**given)

    def over(self, old: RoutineSet) -> RoutineSet:
        given = self.fields()
        if not given:
            raise invalid("Nothing was saved. update_set needs something to change.")
        if "reps" in given:         # one number replaces a range
            given |= {"rep_range_start": None, "rep_range_end": None}
        return old.model_copy(update=given)


Sets = Annotated[list[SetIn], Field(min_length=1, max_length=10)]


def _reps(s: RoutineSet) -> int:
    return s.reps or s.rep_range_start or 1


@dataclass
class Loads:
    """What the log and the routine say this lifter can handle. Where they say nothing, or less than the load asks for,
    the AI gets a warning and the user a caution, because the AI may not pass it on."""
    templates: dict[str, ExerciseTemplate]
    heaviest: dict[str, float]          # kg, by template
    maxes: dict[Lift, float]            # kg, where there is an estimate
    pounds: bool
    warnings: list[str] = field(default_factory=list)
    unknown: dict[str, float] = field(default_factory=dict)     # kg, the heaviest by template
    above: list[str] = field(default_factory=list)

    @classmethod
    async def of(cls, call: Call, template_ids: Iterable[str], routine: Routine | None = None) -> Loads:
        templates = {t.id: t for t in await call.repo.templates()}
        since, wanted = datetime.now(UTC) - timedelta(days=WINDOW_DAYS), set(template_ids)
        lifted = [(e.template_id, s.weight_kg) for w in await call.repo.workouts() if w.start_time >= since
                  for e in w.exercises if e.template_id in wanted for s in e.sets]
        lifted += [(e.template_id, s.weight_kg) for e in (routine.exercises if routine else []) for s in e.sets]
        heaviest: dict[str, float] = {}
        for template_id, kg in lifted:
            if kg:
                heaviest[template_id] = max(kg, heaviest.get(template_id, 0))
        lifts = {classify(t) or is_variant_of(t) for i in wanted if (t := templates.get(i))} - {None}
        maxes = {lift: value for lift in lifts if (value := (await call.progress(lift)).current_e1rm.value)}
        return cls(templates, heaviest, maxes, call.pounds)

    def _kg(self, value: float) -> str:
        return show(Measure(value=value, unit="kg"), self.pounds)

    def check(self, template_id: str, where: str, new: RoutineSet, typed: SetIn, old: RoutineSet | None = None) -> None:
        """`where` it stands in the call, as in edits[0]. The name of the exercise was typed by somebody."""
        kg = new.weight_kg
        if not kg or (old and old.weight_kg and kg <= old.weight_kg and _reps(new) <= _reps(old)):
            return                      # no load, or no harder than the user's own set
        template = self.templates.get(template_id)
        lift = classify(template) if template else None
        limit, best, because = None, None, ""
        if lift in self.maxes:
            reps, top = _reps(new), self.maxes[lift]
            best = top / formula(1, min(reps, MAX_REPS))
            limit = best * (RECORD if reps <= MAX_REPS else 1)      # the estimate says nothing about more reps
            because = f"The user's estimated {LIFT_NAME[lift]} max is {self._kg(top)}" + (
                f", which is about {self._kg(best)} for {min(reps, MAX_REPS)} reps" if reps > 1 else "")
        if (heaviest := self.heaviest.get(template_id)) and (
                limit is None or max(TOO_HEAVY * heaviest, heaviest + SMALL_STEP_KG) < limit):
            limit = max(TOO_HEAVY * heaviest, heaviest + SMALL_STEP_KG)
            because = (f"The heaviest set of this exercise in the routine and in the last {WINDOW_DAYS // 7} weeks is "
                       f"{self._kg(heaviest)}")
        if limit is None:
            self._warn(template, where, kg)
            self.unknown[template_id] = max(kg, self.unknown.get(template_id, 0))
        elif kg > limit:
            said = typed.weight_kg
            slip = f" If you meant pounds, send weight_lb: {said:g} lb is {said * LB_KG:.1f} kg." if (
                said and said * LB_KG <= limit) else ""
            raise invalid(f"Nothing was saved. {self._kg(kg)} in {where} is too heavy. {because}.{slip}")
        elif best and kg > best:
            self._warned(f"{self._kg(kg)} in {where} is above what the log says the user can lift now. {because}. "
                         "Say so to the user.")
            than = f"your estimated {LIFT_NAME[lift]} max of {self._short(self.maxes[lift])}"
            self.above.append(f"{self._short(kg)} is above {than}." if _reps(new) == 1 else
                              f"{self._short(kg)} for {_reps(new)} reps is above what {than} allows, about "
                              f"{self._short(best)}.")

    @property
    def cautions(self) -> list[str]:
        """The same for the user. No name of an exercise: it was typed by somebody, and the edit shows it."""
        said = []
        for template_id, kg in self.unknown.items():
            text = f"Nothing in your log of the last {WINDOW_DAYS // 7} weeks says whether {self._short(kg)} fits."
            parent = is_variant_of(template) if (template := self.templates.get(template_id)) else None
            if parent in self.maxes and kg > self.maxes[parent]:
                text += f" It is above your estimated {LIFT_NAME[parent]} max of {self._short(self.maxes[parent])}."
            said.append(text)
        return list(dict.fromkeys([*said, *self.above]))

    def _short(self, kg: float) -> str:
        return self._kg(kg).replace(".0 ", " ")

    def _warned(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def _warn(self, template: ExerciseTemplate | None, where: str, kg: float) -> None:
        text = (f"There is no set of the exercise in {where} in the last {WINDOW_DAYS // 7} weeks or in this routine, "
                "so nothing here can say whether the load fits. Ask the user.")
        parent = is_variant_of(template) if template else None
        if parent in self.maxes and kg > self.maxes[parent]:
            text += f" It is above their estimated {LIFT_NAME[parent]} max of {self._kg(self.maxes[parent])}."
        self._warned(text)
