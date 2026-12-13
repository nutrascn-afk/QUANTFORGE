import pandas as pd

from scripts.run_strategy_research import (
    STRATEGY_FILTERS, training_score, _resample_hourly_to_4h,
)


def test_research_matrix_covers_bot_strategy_families():
    assert set(STRATEGY_FILTERS) == {
        "all", "trend", "breakout", "mean_reversion", "momentum"
    }
    assert STRATEGY_FILTERS["all"] is None
    assert len({tuple(v or []) for v in STRATEGY_FILTERS.values()}) == 5


def test_training_selection_requires_minimum_trades_and_finite_profit_factor():
    assert training_score({
        "trades": 9, "profit_factor": 2.0,
        "return_pct": 12.0, "max_drawdown": 0.05,
    }) is None
    assert training_score({
        "trades": 10, "profit_factor": None,
        "return_pct": 12.0, "max_drawdown": 0.05,
    }) is None


def test_training_objective_is_return_minus_drawdown_penalty():
    metrics = {
        "trades": 15, "profit_factor": 1.4,
        "return_pct": 8.0, "max_drawdown": 0.06,
    }
    assert training_score(metrics) == 2.0

def test_research_resamples_complete_4h_and_preserves_current_partial_marker():
    start = pd.Timestamp("2026-01-01T00:00:00Z")
    index = pd.date_range(start, periods=9, freq="1h")
    hourly = pd.DataFrame({
        "open": [100.0 + i for i in range(9)],
        "high": [102.0 + i for i in range(9)],
        "low": [99.0 + i for i in range(9)],
        "close": [101.0 + i for i in range(9)],
        "volume": [10.0] * 9,
    }, index=index)
    hourly.attrs["provider"] = "CCXT/test"

    result = _resample_hourly_to_4h(hourly, start + pd.Timedelta(hours=8))

    assert len(result) == 3
    assert list(result.index) == [
        start, start + pd.Timedelta(hours=4), start + pd.Timedelta(hours=8)
    ]
    assert result.iloc[0]["high"] == 105.0
    assert result.iloc[0]["close"] == 104.0
    assert result.iloc[-1]["open"] == 108.0
    assert "1h resampled to 4h" in result.attrs["provider"]

def test_research_fetch_history_falls_back_to_hourly_when_4h_unsupported():
    from scripts.run_strategy_research import fetch_history

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    index = pd.date_range(start, periods=9, freq="1h")
    hourly = pd.DataFrame({
        "open": [100.0 + i for i in range(9)],
        "high": [102.0 + i for i in range(9)],
        "low": [99.0 + i for i in range(9)],
        "close": [101.0 + i for i in range(9)],
        "volume": [10.0] * 9,
    }, index=index)
    hourly.attrs["provider"] = "CCXT/test"

    class FakeMarketData:
        def candles_since(self, symbol, market, timeframe, **kwargs):
            if timeframe == "4h":
                raise RuntimeError("coinbaseexchange Unsupported granularity")
            assert timeframe == "1h"
            return hourly

    result = fetch_history(
        FakeMarketData(), "BTC/USD", "4h",
        start, start + pd.Timedelta(hours=8), max_bars=100,
    )
    assert len(result) == 3
    assert result.index[-1] == start + pd.Timedelta(hours=8)

