"""How a measurement is printed: with the digits the app shows, its uncertainty and its unit."""
from __future__ import annotations

import math

from ..contracts import Measure

LB_KG = 0.45359237
SHOWN: dict[str, tuple[str, float, int]] = {      # by unit of the contract: name, factor to it, decimals
    "m/s": ("m/s", 1, 2), "m": ("cm", 100, 1), "deg": ("degrees", 1, 0), "%": ("%", 1, 1), "kg": ("kg", 1, 1),
    "kg/week": ("kg/week", 1, 2), "s": ("s", 1, 2)}


def show(value: Measure, pounds: bool = False, margin: bool = False) -> str:
    """The margin is one standard deviation, never rounded down to nothing."""
    unit, scale, decimals = SHOWN.get(value.unit, (value.unit, 1, 2))
    if pounds and unit.startswith("kg"):
        unit, scale, decimals = unit.replace("kg", "lb"), 1 / LB_KG, 2 if "/" in unit else 0
    shown = f"{round(value.value * scale, decimals) + 0:.{decimals}f}"
    if margin and value.sigma:
        sigma = value.sigma * scale
        shown += f" ± {sigma:.{max(decimals, -math.floor(math.log10(sigma)))}f}"
    return f"{shown}{'' if unit == '%' else ' '}{unit}"


def shown(value: Measure, pounds: bool | None = False) -> str:
    """With its uncertainty. `pounds` None: the reader's unit is not known to this app, so weights come in both."""
    if not value.unit.startswith("kg") or pounds is False:
        return show(value, margin=True)
    return f"{show(value, bool(pounds), margin=True)} ({show(value, not pounds, margin=pounds is True)})"


def chance(p: float) -> str:
    """Neither a simulation nor six sessions can promise 0% or 100%."""
    return "over 99%" if p > 0.99 else "under 1%" if p < 0.01 else f"{p:.0%}"
