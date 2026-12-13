import numpy as np
import pandas as pd
import pytest
import backend.backtest as bt
from backend.strategy import Signal


def test_backtest_trade_pnl_includes_entry_and_exit_fees(monkeypatch):
    n = 100
    close = np.full(n, 100.0)
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    frame = pd.DataFrame({
        "open": close - .1, "high": close + 1,
        "low": close - 1, "close": close, "volume": 1000,
    }, index=idx)
    signal = Signal("TEST", "long", 100.0, 95.0, 100.5, .7,
                    "TREND_EMA_RSI", "fee accounting test")
    monkeypatch.setattr(
        bt, "generate_ranked_candidates",
        lambda data, symbol, **kwargs: ([signal], [signal], {"status": "complete"}),
    )
    result = bt.run_backtest(frame)
    assert result["trades"] >= 1
    trade = result["trade_log"][0]
    assert trade["fees"] > 0
    expected = (trade["exit"] - trade["entry"]) * trade["quantity"] - trade["fees"]
    assert trade["pnl"] == pytest.approx(expected)


def test_backtest_evaluation_start_uses_earlier_bars_only_for_warmup():
    n = 100
    close = np.full(n, 100.0)
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": 1000,
    }, index=idx)
    result = bt.run_backtest(frame, evaluation_start=40)
    assert len(result["equity_curve"]) == 60
