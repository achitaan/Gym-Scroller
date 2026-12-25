from eval.check import failures

RESULTS = {"numeric": {"baseline": {"mae": 0.02, "bias": -0.03, "stick": None}},
           "pixels": {"clean": [{"rmse": 1.0}, {"rmse": 3.0}]}}


def test_gate_catches_the_worst_clip_and_the_sign():
    assert not failures(RESULTS, {"numeric/baseline/mae": {"max": 0.02}, "pixels/clean/rmse": {"max": 3}})
    assert len(failures(RESULTS, {"numeric/baseline/bias": {"max": 0.02}})) == 1
    assert len(failures(RESULTS, {"pixels/clean/rmse": {"max": 2}})) == 1


def test_gate_does_not_pass_on_missing_numbers():
    assert len(failures(RESULTS, {"numeric/baseline/stick": {"max": 1}, "numeric/gone/mae": {"max": 1}})) == 2
    assert failures(RESULTS | {"pixels": None}, {"pixels/clean/rmse": {"max": 1}}) == []
