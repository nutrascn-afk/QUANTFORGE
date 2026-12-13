import numpy as np
import pandas as pd
import pytest

from backend.strategy import Signal


@pytest.mark.parametrize(("timeframe", "minutes_per_bar"), [("4h", 240), ("1d", 1440)])
def test_higher_timeframe_signal_is_exited_on_one_minute_bars(monkeypatch, timeframe, minutes_per_bar):
    import backend.backtest as backtest

    signal_index = pd.date_range("2026-01-01", periods=63,
        freq="4h" if timeframe == "4h" else "1D", tz="UTC")
    signal_close = np.full(len(signal_index), 100.0)
    signal_frame = pd.DataFrame({
        "open": signal_close, "high": signal_close + 1,
        "low": signal_close - 1, "close": signal_close,
        "volume": np.full(len(signal_index), 1000.0),
    }, index=signal_index)

    minute_index = pd.date_range(signal_index[0], periods=63 * minutes_per_bar,
        freq="min", tz="UTC")
    minute_close = np.full(len(minute_index), 100.0)
    minute_low = np.full(len(minute_index), 99.0)
    minute_high = np.full(len(minute_index), 101.0)
    entry_index = 61 * minutes_per_bar
    minute_low[entry_index] = 94.0
    minute_frame = pd.DataFrame({
        "open": minute_close, "high": minute_high,
        "low": minute_low, "close": minute_close,
        "volume": np.full(len(minute_index), 10.0),
    }, index=minute_index)

    signal = Signal("BTC/USDT", "long", 100.0, 95.0, 110.0, 0.9,
        "TREND_EMA_RSI", "1m exit replay regression")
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
        signal_frame, minute_frame, timeframe, symbol="BTC/USDT",
        fee_rate=0, spread_bps=0, slippage_bps=0, market="stock",
    )

    assert result["signal_timeframe"] == timeframe
    assert result["exit_timeframe"] == "1m"
    assert result["trades"] == 1
    assert result["trade_log"][0]["exit_reason"] == "stop"
    assert result["trade_log"][0]["exit"] == 95.0
    assert result["trade_log"][0]["bars_held"] == 0

def test_crypto_intrabar_replay_rejects_missing_signal_timeframe_candle():
    import backend.backtest as backtest

    signal_index = pd.date_range("2026-01-01", periods=64, freq="4h", tz="UTC")
    signal_close = np.full(len(signal_index), 100.0)
    signal_frame = pd.DataFrame({
        "open": signal_close, "high": signal_close + 1,
        "low": signal_close - 1, "close": signal_close,
        "volume": np.full(len(signal_index), 1000.0),
    }, index=signal_index).drop(signal_index[20])
    minute_index = pd.date_range(signal_index[0], periods=64 * 240,
        freq="min", tz="UTC")
    minute_close = np.full(len(minute_index), 100.0)
    minute_frame = pd.DataFrame({
        "open": minute_close, "high": minute_close + 1,
        "low": minute_close - 1, "close": minute_close,
        "volume": np.full(len(minute_index), 10.0),
    }, index=minute_index)

    with pytest.raises(ValueError, match="missing 4h candles"):
        backtest.run_intrabar_backtest(
            signal_frame, minute_frame, "4h", market="crypto"
        )

def test_intrabar_replay_accepts_partial_current_signal_interval(monkeypatch):
    import backend.backtest as backtest

    signal_index = pd.date_range("2026-01-01", periods=63, freq="1h", tz="UTC")
    close = np.full(len(signal_index), 100.0)
    signal_frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": np.full(len(signal_index), 1000.0),
    }, index=signal_index)
    # Cover all earlier intervals and only the first 30 minutes of the final one.
    minute_index = pd.date_range(signal_index[0], periods=62 * 60 + 30,
        freq="min", tz="UTC")
    minute_close = np.full(len(minute_index), 100.0)
    minute_frame = pd.DataFrame({
        "open": minute_close, "high": minute_close + 1,
        "low": minute_close - 1, "close": minute_close,
        "volume": np.full(len(minute_index), 10.0),
    }, index=minute_index)

    monkeypatch.setattr(backtest, "generate_ranked_candidates",
        lambda *args, **kwargs: ([], [], {"status": "no_valid_candidates"}))
    monkeypatch.setattr(backtest, "volatility_forecast",
        lambda frame: {"volatility_regime": "stable"})
    context_ends = []
    monkeypatch.setattr(backtest, "market_regime",
        lambda frame: context_ends.append(frame.index[-1]) or
            {"regime": "unknown", "confidence": 0.0})
    monkeypatch.setattr(backtest, "anomaly_detection",
        lambda frame: {"anomaly": False})
    monkeypatch.setattr(backtest, "black_swan_risk",
        lambda *args, **kwargs: {"level": "low"})
    monkeypatch.setattr(backtest, "risk_throttle",
        lambda *args, **kwargs: {"risk_multiplier": 1.0})

    result = backtest.run_intrabar_backtest(
        signal_frame, minute_frame, "1h", market="stock",
        fee_rate=0, spread_bps=0, slippage_bps=0,
    )

    assert result["trades"] == 0
    assert result["data_end"] == str(minute_index[-1])
    assert context_ends
    assert all(timestamp < signal_index[-1] for timestamp in context_ends)

