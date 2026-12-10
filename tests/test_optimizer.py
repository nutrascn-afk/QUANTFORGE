import pytest
from backend.optimizer import DEFAULT_PARAMS, validate_candidate


def test_candidate_accepts_bounded_parameters():
    candidate = validate_candidate({"fast_period": 12, "slow_period": 40, "stop_atr": 1.8})
    assert candidate["fast_period"] == 12
    assert candidate["slow_period"] == 40
    assert candidate["stop_atr"] == 1.8
    assert candidate["reward_r"] == DEFAULT_PARAMS["reward_r"]


@pytest.mark.parametrize("params", [
    {"fast_period": 40, "slow_period": 20},
    {"fast_period": 10, "slow_period": 101},
    {"rsi_long_min": 70, "rsi_long_max": 72},
    {"stop_atr": 0.5},
    {"reward_r": 9},
])
def test_candidate_rejects_out_of_bounds_parameters(params):
    with pytest.raises(ValueError):
        validate_candidate(params)


def test_candidate_rejects_fast_period_not_below_slow():
    with pytest.raises(ValueError):
        validate_candidate({"fast_period": 50, "slow_period": 50})
