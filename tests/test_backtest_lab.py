import numpy as np
import pandas as pd
import pytest

import backend.backtest as bt


def sample_frame(n=120):
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    close = 100 + np.sin(np.arange(n) / 5) * 2 + np.arange(n) * .01
    return pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": np.full(n, 1000.0),
    }, index=idx)


def test_backtest_reports_cost_and_risk_diagnostics():
    result = bt.run_backtest(sample_frame())
    for key in ("profit_factor", "expectancy", "average_win", "average_loss",
                "max_drawdown", "sharpe_per_bar", "sortino_per_bar",
                "bars_evaluated", "exposure_pct", "total_fees",
                "buy_hold_return_pct", "cost_assumptions", "execution_model"):
        assert key in result
    assert result["bars_evaluated"] == len(result["equity_curve"])
    assert 0 <= result["exposure_pct"] <= 1
    assert result["total_fees"] >= 0


@pytest.mark.parametrize("kwargs", [
    {"initial_balance": 0}, {"fee_rate": -0.1}, {"spread_bps": -1},
    {"slippage_bps": float("nan")}, {"risk_fraction": 0},
    {"risk_fraction": 1}, {"fast_period": 50, "slow_period": 20},
])
def test_backtest_rejects_invalid_configuration(kwargs):
    with pytest.raises(ValueError):
        bt.run_backtest(sample_frame(), **kwargs)


def test_stop_first_policy_when_stop_and_target_both_touched(monkeypatch):
    from backend.strategy import Signal

    frame = sample_frame(100)
    frame["open"] = 100.0
    frame["high"] = 101.0
    frame["low"] = 99.0
    frame["close"] = 100.0
    frame.loc[frame.index[61], "high"] = 110.0
    frame.loc[frame.index[61], "low"] = 90.0
    signal = Signal("TEST", "long", 100.0, 95.0, 105.0, .7,
                    "TREND_EMA_RSI", "stop-first replay test")
    monkeypatch.setattr(
        bt, "generate_ranked_candidates",
        lambda data, symbol, **kwargs: ([signal], [signal], {"status": "complete"}),
    )
    result = bt.run_backtest(
        frame, fee_rate=0, spread_bps=0, slippage_bps=0,
        risk_fraction=.01, stop_atr=1, reward_r=1,
    )
    assert result["trade_log"]
    assert result["trade_log"][0]["exit_reason"] == "stop"
        assert result["trade_log"][0]["exit_reason"] == "stop_loss"
