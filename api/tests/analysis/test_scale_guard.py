from datetime import UTC, datetime

import pytest

from second_attempt.analysis import analyse_set
from second_attempt.contracts import AnalyseRequest, Lift
from tests.analysis.simulate import simulate_set

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def run(lift, **kwargs):
    tracked, _ = simulate_set(lift, 3, seed=1, **kwargs)
    return analyse_set(AnalyseRequest(tracked=tracked), id="x", now=NOW)


@pytest.mark.parametrize("lift", list(Lift))
def test_ring_on_the_hub_hides_speeds_instead_of_reporting_wrong_ones(lift):
    result = run(lift, scale_error=1.28)       # the hub is about 2.3 times smaller than the rim
    assert "scale_implausible" in [i.code for i in result.issues]
    assert result.trajectory.v_mps is None
    assert len(result.reps) == 3
    assert all(r.mean_velocity.value is None and r.mean_velocity.reason for r in result.reps)


@pytest.mark.parametrize("lift", list(Lift))
def test_honest_scale_is_left_alone(lift):
    result = run(lift, scale_error=0.05)
    assert "scale_implausible" not in [i.code for i in result.issues]
    assert all(r.mean_velocity.value for r in result.reps)
