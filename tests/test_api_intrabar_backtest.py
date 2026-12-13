import pandas as pd

from backend.main import BacktestRequest


def test_crypto_higher_timeframe_api_backtest_uses_intrabar_engine(monkeypatch):
    import backend.main as main

    now = pd.Timestamp.now(tz="UTC").floor("min") - pd.Timedelta(minutes=1)
    boundary = now.floor("4h")
    index = pd.date_range(end=boundary, periods=70, freq="4h")
    close = [100.0] * len(index)
    signal_frame = pd.DataFrame({
        "open": close, "high": [101.0] * len(index),
        "low": [99.0] * len(index), "close": close,
        "volume": [1000.0] * len(index),
    }, index=index)
    minute_frame = pd.DataFrame()
    minute_frame.attrs["provider"] = "CCXT/test"
    calls = []

    monkeypatch.setattr(main.market_data, "candles_since",
        lambda symbol, market, timeframe, **kwargs: calls.append(
            ("signal", timeframe, kwargs["max_bars"])
        ) or signal_frame)
    monkeypatch.setattr(main, "_fetch_backtest_minute_history",
        lambda symbol, market, start, end: calls.append(
            ("minute", start, end)
        ) or minute_frame)
    monkeypatch.setattr(main, "run_intrabar_backtest",
        lambda signal, minute, timeframe, **kwargs: {
            "signal_timeframe": timeframe, "exit_timeframe": "1m",
            "trades": 0, "warning": "replay test",
        })
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)

    result = main.backtest(BacktestRequest(
        symbol="BTC/USD", market="crypto", timeframe="4h", limit=500
    ))

    assert result["intrabar_replay"] is True
    assert result["execution_timeframe"] == "1m"
    assert result["trailing_atr_timeframe"] == "1h"
    assert result["data_provider"] == "CCXT/test"
    assert calls[0][0:2] == ("signal", "4h")
    assert calls[1][0] == "minute"
    assert calls[1][1] == signal_frame.index[61] - pd.Timedelta(hours=60)


def test_non_crypto_api_backtest_discloses_no_intrabar_replay(monkeypatch):
    import backend.main as main

    frame = pd.DataFrame({
        "open": [100.0] * 70, "high": [101.0] * 70,
        "low": [99.0] * 70, "close": [100.0] * 70,
        "volume": [1000.0] * 70,
    }, index=pd.date_range("2026-01-01", periods=70, freq="1h", tz="UTC"))
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    captured = {}
    def fake_backtest(*args, **kwargs):
        captured.update(kwargs)
        return {"trades": 0, "warning": "signal-timeframe replay"}
    monkeypatch.setattr(main, "run_backtest", fake_backtest)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)

    result = main.backtest(BacktestRequest(
        symbol="AAPL", market="stock", timeframe="1h", limit=500
    ))

    assert result["intrabar_replay"] is False
    assert result["execution_timeframe"] == "1h"
    assert "does not claim 1m intrabar replay" in result["warning"]
    assert captured["max_exposure"] == main.settings.max_exposure
    assert captured["max_daily_loss"] == main.settings.max_daily_loss
    assert captured["max_drawdown"] == main.settings.max_drawdown

def test_api_resamples_only_complete_hourly_bars_when_4h_is_unsupported(monkeypatch):
    import backend.main as main

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    index = pd.date_range(start, periods=9, freq="1h")
    hourly = pd.DataFrame({
        "open": [100.0 + i for i in range(9)],
        "high": [102.0 + i for i in range(9)],
        "low": [99.0 + i for i in range(9)],
        "close": [101.0 + i for i in range(9)],
        "volume": [10.0] * 9,
    }, index=index)

    def fake_candles_since(symbol, market, timeframe, **kwargs):
        if timeframe == "4h":
            raise RuntimeError("coinbaseexchange Unsupported granularity")
        assert timeframe == "1h"
        assert kwargs["max_bars"] == 16
        return hourly

    monkeypatch.setattr(main.market_data, "candles_since", fake_candles_since)
    result = main._fetch_backtest_signal_history(
        "BTC/USD", "crypto", "4h", start, start + pd.Timedelta(hours=8), 2
    )

    assert len(result) == 3
    assert list(result.index) == [
        start, start + pd.Timedelta(hours=4), start + pd.Timedelta(hours=8)
    ]
    assert result.iloc[0]["open"] == 100.0
    assert result.iloc[0]["high"] == 105.0
    assert result.iloc[0]["low"] == 99.0
    assert result.iloc[0]["close"] == 104.0
    assert result.iloc[-1]["open"] == 108.0  # current partial bucket is an interval marker only
    assert "1h resampled to 4h" in result.attrs["provider"]

