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


def test_walk_forward_uses_expanding_train_and_three_untouched_test_folds(monkeypatch):
    import numpy as np
    import pandas as pd
    import backend.optimizer as optimizer

    frame = pd.DataFrame({
        "open": np.linspace(100, 120, 900),
        "high": np.linspace(101, 121, 900),
        "low": np.linspace(99, 119, 900),
        "close": np.linspace(100, 120, 900),
        "volume": np.full(900, 1000),
    }, index=pd.date_range("2024-01-01", periods=900, freq="h", tz="UTC"))
    calls = []

    def fake_metrics(data, params, initial, fee, spread, slippage, risk, evaluation_start=0):
        calls.append((len(data), params["fast_period"], evaluation_start))
        is_candidate = params["fast_period"] == 12
        return {
            "return_pct": 2.0 if is_candidate else 1.0,
            "max_drawdown": .02,
            "trades": 10,
            "expectancy": 1.0,
            "trade_log": [{"pnl": 1.0}] * 10,
        }

    monkeypatch.setattr(optimizer, "_metrics", fake_metrics)
    result = optimizer._walk_forward_symbol(
        frame, {**DEFAULT_PARAMS, "fast_period": 12, "slow_period": 40},
        10000, .001, 2, 3, .005, folds=3,
    )
    assert result["status"] == "complete"
    assert result["fold_count"] if "fold_count" in result else len(result["folds"]) == 3
    assert len(result["folds"]) == 3
    assert result["oos_trades"] == 30
    assert all(call[2] == 110 for call in calls)
    assert all(fold["selected_parameters"]["fast_period"] == 12 for fold in result["folds"])
