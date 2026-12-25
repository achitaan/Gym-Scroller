"""Dynamic time warping: match two reps moment by moment, although one is slower than the other.

Follows the textbook definition (Sakoe and Chiba, 1978). Cells on one anti-diagonal of the cost table do not depend
on each other, so each diagonal is computed in one step.
"""
from __future__ import annotations

from typing import NamedTuple

import numpy as np

BOTH, FIRST, SECOND = 0, 1, 2       # which curve moved on; on a tie both do, the straightest match


class Alignment(NamedTuple):
    distance: float                 # mean difference between matched moments
    pairs: list[tuple[int, int]]    # matched sample numbers, from start to end


def align(first: np.ndarray, second: np.ndarray, band: int) -> Alignment:
    """The cheapest match from start to start and end to end, at most ``band`` samples apart."""
    rows, columns = first.size, second.size
    band = max(band, abs(rows - columns))
    move = np.zeros((rows, columns), np.int8)
    previous = before = np.full(rows + 1, np.inf)       # totals on the last two diagonals; entry i + 1 is row i
    for diagonal in range(rows + columns - 1):
        lowest = max(0, diagonal - columns + 1, -((band - diagonal) // 2))
        highest = min(rows - 1, diagonal, (diagonal + band) // 2)
        i = np.arange(lowest, highest + 1)
        j = diagonal - i
        arrivals = np.stack([before[i], previous[i], previous[i + 1]])
        choice = arrivals.argmin(axis=0)
        reached = arrivals[choice, np.arange(i.size)] if diagonal else np.zeros(1)
        totals = np.full(rows + 1, np.inf)
        totals[i + 1] = np.abs(first[i] - second[j]) + reached
        move[i, j] = choice
        before, previous = previous, totals

    i, j = rows - 1, columns - 1
    pairs = [(i, j)]
    while i or j:
        step = move[i, j]
        i, j = i - (step != SECOND), j - (step != FIRST)
        pairs.append((i, j))
    return Alignment(float(previous[rows] / len(pairs)), pairs[::-1])
