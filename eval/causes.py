"""Does the leading explanation match the cause a set was simulated with? ``python -m eval.causes --out eval/results``

Eight kinds of sets whose cause is known because we made them. The first tables compare the ranking with and without the
weight that counter-evidence takes off (``failure.COUNTER_SHARE``). The last ones ask how often the leading explanation
is the true one when the app calls it settled, and when it does not. How each cause shows in a bar path is our idea of
it, so this tests that the ranking follows from the measurements. It cannot show that real misses look like this.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
from second_attempt.analysis import analyse_set, failure
from second_attempt.contracts import AnalyseRequest, FailurePattern, Lift, LoggedSet, SetAnalysis, SimilarSet
from tests.analysis.simulate import _concentric_shape, simulate_set

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LOAD = 100.0
SHOWN = [FailurePattern.grind_sticking, FailurePattern.fatigue_decay, FailurePattern.bar_drift,
         FailurePattern.load_jump, FailurePattern.inconclusive]
CAUSES = {
    "weak position, missed": FailurePattern.grind_sticking,
    "fatigue, missed": FailurePattern.fatigue_decay,
    "fatigue, all made": FailurePattern.fatigue_decay,
    "bar path, missed": FailurePattern.bar_drift,
    "bar path, all made": FailurePattern.bar_drift,
    "load too heavy, missed": FailurePattern.load_jump,
    "easy set": FailurePattern.inconclusive,
    "weak position, all made": FailurePattern.grind_sticking,       # last, because the place in this list is a seed
}


def _set(cause: str, lift: Lift, rng: np.random.Generator) -> SetAnalysis:
    """What differs between the causes: how fast speed falls, how deep the dip is, how the miss comes, and the log."""
    def draw(low: float, high: float) -> float:
        return float(rng.uniform(low, high))

    kind, missed = cause.split(",")[0], cause.endswith("missed")
    dip, at = draw(0.2, 0.45), draw(0.35, 0.6)
    options = {"reps": int(rng.integers(3, 7)), "velocity_decay": draw(0.0, 0.03), "drift_m": draw(0.0, 0.03)}
    if kind == "weak position":
        dip = draw(0.5, 0.75)
        options |= {"sudden_miss": True}
    elif kind == "fatigue":
        options |= {"velocity_decay": draw(0.08, 0.14)}
    elif kind == "bar path":
        options |= {"drift_growth_m": draw(0.05, 0.08) / options["reps"], "sudden_miss": True}
    elif kind == "load too heavy":
        options |= {"reps": int(rng.integers(1, 3))}
    u = np.linspace(0, 1, 1000)
    shape = _concentric_shape(u, dip, at, False)
    stuck = float(shape[u <= at].sum() / shape.sum())             # a miss stops where a full rep is slowest
    tracked, _ = simulate_set(lift, fail_last=missed, dip=dip, dip_at=at, fail_fraction=stuck, pose=False,
                              first_velocity=draw(0.3, 0.55), scale_error=float(rng.normal(0, 0.02)),
                              seed=int(rng.integers(1 << 31)), **options)
    heaviest = LOAD / (1 + (draw(0.08, 0.15) if kind == "load too heavy" else draw(-0.05, 0.02)))
    logged = SimilarSet(workout_id="w", workout_title="", day=date(2025, 12, 20), exercise_title="", similarity=0.9,
                        set=LoggedSet(index=0, weight_kg=heaviest, reps=options["reps"]), why="")
    return analyse_set(AnalyseRequest(tracked=tracked, load_kg=LOAD), id="eval", now=NOW, history=[logged])


def run(sets_per_lift: int, seed: int, counter_share: float) -> dict[str, dict]:
    usual, failure.COUNTER_SHARE = failure.COUNTER_SHARE, counter_share
    try:
        rows = {}
        for row, (cause, truth) in enumerate(CAUSES.items()):
            led, support, objected, verdicts = Counter(), [], 0, []
            for k in range(sets_per_lift * len(Lift)):
                lift = list(Lift)[k % len(Lift)]
                found = _set(cause, lift, np.random.default_rng([seed, row, k])).failure
                ranked = found.hypotheses
                verdicts.append((found, truth, cause.endswith("missed")))
                led[ranked[0].pattern] += 1
                support.append(next((h.likelihood for h in ranked if h.pattern is truth), 0.0))
                objected += any(h.pattern is truth and h.counter_evidence for h in ranked)
            rows[cause] = {"led": led, "right": led[truth] / len(support), "support": float(np.mean(support)),
                           "objected": objected / len(support), "verdicts": verdicts}
        return rows
    finally:
        failure.COUNTER_SHARE = usual


def table(rows: dict[str, dict]) -> list[str]:
    head = ["Simulated cause", *(p.value for p in SHOWN), "Right", "Mean support of the true cause",
            "Counter-evidence against the true cause"]
    lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    for cause, r in rows.items():
        cells = [cause, *(str(r["led"][p]) for p in SHOWN), f"{r['right']:.0%}", f"{r['support']:.2f}",
                 f"{r['objected']:.0%}"]
        lines.append("| " + " | ".join(cells) + " |")
    right = np.mean([r["right"] for r in rows.values()])
    return [*lines, "", f"Right over all rows: {right:.1%}. Mean support of the true cause: "
                        f"{np.mean([r['support'] for r in rows.values()]):.3f}."]


def settled_table(rows: dict[str, dict]) -> list[str]:
    """Only sets where a cause leads. "This clip cannot settle it" makes no claim that could be wrong."""
    named = [v for r in rows.values() for v in r["verdicts"]
             if v[0].hypotheses[0].pattern is not FailurePattern.inconclusive]
    stops = [(f, truth) for f, truth, missed in named
             if missed and f.hypotheses[0].pattern is FailurePattern.grind_sticking]
    others = [(f, truth) for f, truth, missed in named
              if not (missed and f.hypotheses[0].pattern is FailurePattern.grind_sticking)]

    def clear(factor: float) -> list:
        return [(f, t) for f, t in stops if all(f.hypotheses[0].likelihood >= factor * h.likelihood
                                                for h in f.hypotheses[1:])]

    def line(name: str, group: list) -> str:
        right = sum(f.hypotheses[0].pattern is t for f, t in group)
        second = sum(f.runner_up is t for f, t in group)
        share = (lambda n: f"{n} ({n / len(group):.0%})") if group else (lambda n: "0")
        return f"| {name} | {len(group)} | {share(right)} | {share(second)} | {share(len(group) - right - second)} |"

    shipped = stops + others
    return ["| Sets where a cause leads | Sets | The lead was right | The runner-up was right | Neither |",
            "| --- | --- | --- | --- | --- |",
            line("settled", [x for x in shipped if x[0].settled]),
            line("not settled", [x for x in shipped if not x[0].settled]),
            line("not settled, a sticking point after a miss", [x for x in stops if not x[0].settled]),
            line("not settled, all others", [x for x in others if not x[0].settled]), "",
            "A sticking point after a miss is never called settled. Without that exception, these would have been:", "",
            "| Lead has at least | Sets | The lead was right |", "| --- | --- | --- |",
            *(f"| {k:g} times the support of every other line | {len(g)} | "
              f"{sum(f.hypotheses[0].pattern is t for f, t in g) / max(1, len(g)):.0%} |"
              for k in (failure.CLEAR_LEAD, 3.0) for g in [clear(k)])]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--seed", type=int, default=20261225)
    parser.add_argument("--sets", type=int, default=30, help="simulated sets per lift and cause")
    args = parser.parse_args()
    lines = ["# Does the leading explanation match the simulated cause?", "", f"Generated by `python -m eval.causes`. "
             f"Seed {args.seed}, {args.sets * len(Lift)} sets per row. The columns count which explanation led.", ""]
    for title, share in (("Counter-evidence listed but without weight", 0.0),
                         (f"As shipped: a misfit takes {failure.COUNTER_SHARE:.0%} off", failure.COUNTER_SHARE)):
        rows = run(args.sets, args.seed, share)
        lines += [f"## {title}", "", *table(rows), ""]
    lines += ["## Is the leading explanation settled?", "", *settled_table(rows), ""]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "causes.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
