import numpy as np
import pandas as pd

from backend.strategy import Signal

# Regression coverage for realized intrabar losses and immediate risk-lock latching.


def test_realized_intrabar_stop_loss_latches_daily_lock_before_next_signal(monkeypatch):
    import backend.backtest as backtest

    signal_index = pd.date_range("2026-01-01", periods=63, freq="1h", tz="UTC")
    close = np.full(len(signal_index), 100.0)
    signal_frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": np.full(len(close), 1000.0),
    }, index=signal_index)

    minute_index = pd.date_range(signal_index[0], periods=63 * 60, freq="min", tz="UTC")
    minute_close = np.full(len(minute_index), 100.0)
    minute_low = np.full(len(minute_index), 99.0)
    minute_high = np.full(len(minute_index), 101.0)
    # Stop the first position on the final minute of its signal interval.
    # The candle then closes back at 100, hiding the realized stop loss from
    # a close-only equity mark.
    stop_minute = 62 * 60 - 1
    minute_low[stop_minute] = 94.0
    minute_frame = pd.DataFrame({
        "open": minute_close, "high": minute_high, "low": minute_low,
        "close": minute_close, "volume": np.full(len(minute_index), 10.0),
    }, index=minute_index)

    signal = Signal(
        "BTC/USD", "long", 100.0, 95.0, 110.0, 0.9,
        "TREND_EMA_RSI", "realized daily-loss lock regression",
    )
    monkeypatch.setattr(backtest, "generate_ranked_candidates",
        lambda *args, **kwargs: ([signal], [signal], {"status": "complete"}))
    monkeypatch.setattr(backtest, "volatility_forecast",
        lambda frame: {"volatility_regime": "stable"})
    monkeypatch.setattr(backtest, "market_regime",
        lambda frame: {"regime": "trend", "confidence": 0.9})
    monkeypatch.setattr(backtest, "anomaly_detection",
        lambda frame: {"anomaly": False})
    monkeypatch.setattr(backtest, "black_swan_risk",
        lambda *args, **kwargs: {"level": "low"})
    monkeypatch.setattr(backtest, "risk_throttle",
        lambda *args, **kwargs: {"risk_multiplier": 1.0})

    result = backtest.run_intrabar_backtest(
        signal_frame, minute_frame, "1h",
        initial_balance=10_000, fee_rate=0, spread_bps=0, slippage_bps=0,
        risk_fraction=0.005, max_daily_loss=0.001, max_drawdown=0.5,
        market="stock", evaluation_start=61, trailing_enabled=False,
    )

    assert result["trades"] == 1
    assert result["trade_log"][0]["exit_reason"] == "stop"
    assert result["final_equity"] < 10_000
    assert result["open_position_at_end"] is False
    assert result["hard_risk_lock"] == "Daily loss limit reached."
