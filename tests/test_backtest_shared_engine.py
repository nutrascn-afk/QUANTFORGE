import numpy as np
import pandas as pd

from backend.strategy import Signal


def flat_ohlcv(n=100, entry_bar_low=99.0):
    index = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    close = np.full(n, 100.0)
    low = np.full(n, 99.0)
    low[61] = entry_bar_low
    return pd.DataFrame({
        "open": close,
        "high": close + 1.0,
        "low": low,
        "close": close,
        "volume": np.full(n, 1000.0),
    }, index=index)


def test_backtest_calls_shared_candidate_engine_and_uses_strategy_ensemble(monkeypatch):
    import backend.backtest as backtest

    signal = Signal("TEST", "long", 100.0, 95.0, 110.0, 0.7,
                    "DONCHIAN_BREAKOUT", "shared-engine test")
    calls = []

    def candidates(frame, symbol, **kwargs):
        calls.append((len(frame), symbol))
        return [signal], [signal], {"status": "complete"}

    monkeypatch.setattr(backtest, "generate_ranked_candidates", candidates)
    result = backtest.run_backtest(flat_ohlcv(), fee_rate=0, spread_bps=0, slippage_bps=0)

    assert calls
    assert calls[0][1] == "BACKTEST"
    assert result["parameters"]["engine"] == "shared_live_strategy_ensemble"
    assert result["open_position_at_end"] is True
    assert result["trade_log"] == []


def test_backtest_uses_shared_stop_first_exit_on_entry_bar(monkeypatch):
    import backend.backtest as backtest

    signal = Signal("TEST", "long", 100.0, 95.0, 110.0, 0.7,
                    "TREND_EMA_RSI", "entry-bar stop test")
    monkeypatch.setattr(
        backtest, "generate_ranked_candidates",
        lambda frame, symbol, **kwargs: ([signal], [signal], {"status": "complete"}),
    )
    result = backtest.run_backtest(
        flat_ohlcv(entry_bar_low=94.0),
        fee_rate=0, spread_bps=0, slippage_bps=0,
    )

    assert result["trades"] == 1
    assert result["trade_log"][0]["exit_reason"] == "stop"
    assert result["trade_log"][0]["exit"] == 95.0
    assert result["trade_log"][0]["bars_held"] == 0


def test_backtest_long_only_filter_rejects_short_engine_candidates(monkeypatch):
    import backend.backtest as backtest

    short_signal = Signal("TEST", "short", 100.0, 105.0, 90.0, 0.7,
                          "TREND_EMA_RSI", "short-only candidate")
    monkeypatch.setattr(
        backtest, "generate_ranked_candidates",
        lambda frame, symbol, **kwargs: ([short_signal], [short_signal], {"status": "complete"}),
    )
    result = backtest.run_backtest(flat_ohlcv(), long_only=True)
    assert result["trades"] == 0
    assert result["open_position_at_end"] is False


def test_backtest_applies_live_loss_streak_throttle_with_simulated_market_time(monkeypatch):
    import backend.backtest as backtest

    frame = flat_ohlcv()
    frame["high"] = 101.5
    frame["low"] = 98.5
    signal = Signal("TEST", "long", 100.0, 99.0, 102.0, 0.7,
                    "TREND_EMA_RSI", "repeatable stop-out")
    monkeypatch.setattr(
        backtest, "generate_ranked_candidates",
        lambda data, symbol, **kwargs: ([signal], [signal], {"status": "complete"}),
    )
    result = backtest.run_backtest(
        frame, fee_rate=0, spread_bps=0, slippage_bps=0,
        volatility_regime="stable",
    )

    # Three losses halve risk on entries four and five. The fifth loss
    # starts a 24-hour simulated-time cooldown; once it expires, risk is
    # capped at 25% and a later entry can resume.
    assert result["trades"] == 6
    assert [trade["risk_multiplier"] for trade in result["trade_log"]] == [1.0, 1.0, 1.0, 0.5, 0.5, 0.25]
    assert all(trade["pnl"] < 0 for trade in result["trade_log"])


def test_backtest_enforces_latched_paper_drawdown_limit(monkeypatch):
    import backend.backtest as backtest

    frame = flat_ohlcv()
    frame["high"] = 101.5
    frame["low"] = 98.5
    signal = Signal("TEST", "long", 100.0, 99.0, 102.0, 0.7,
                    "TREND_EMA_RSI", "drawdown lock test")
    monkeypatch.setattr(
        backtest, "generate_ranked_candidates",
        lambda data, symbol, **kwargs: ([signal], [signal], {"status": "complete"}),
    )
    result = backtest.run_backtest(
        frame, fee_rate=0, spread_bps=0, slippage_bps=0,
        volatility_regime="stable", max_drawdown=0.001,
    )
    assert result["trades"] == 1
    assert result["hard_risk_lock"] == "Maximum drawdown reached."
