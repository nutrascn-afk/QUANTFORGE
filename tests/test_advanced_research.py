import numpy as np
import pandas as pd

from backend.advanced_research import (
    breakout_research, cointegration_diagnostic, cross_asset_momentum,
    mean_reversion_research, replay_execution,
)


def frame_from_close(close, volume=None):
    close = np.asarray(close, dtype=float)
    idx = pd.date_range("2025-01-01", periods=len(close), freq="h", tz="UTC")
    return pd.DataFrame({
        "open": close * 0.999, "high": close * 1.004, "low": close * 0.996,
        "close": close, "volume": np.asarray(volume if volume is not None else np.full(len(close), 1000.0)),
    }, index=idx)


def test_mean_reversion_research_reports_cost_adjusted_metrics():
    x = np.arange(260)
    close = 100 + 3 * np.sin(x / 5.0) + 0.2 * np.sin(x / 1.7)
    result = mean_reversion_research(frame_from_close(close), "TEST")
    assert result["status"] == "complete"
    assert result["strategy"] == "mean_reversion_zscore_rsi"
    assert result["net_of_estimated_costs"] is True
    assert result["max_drawdown"] >= 0
    assert result["research_only"] is True


def test_breakout_research_reports_cost_adjusted_metrics():
    rng = np.random.default_rng(42)
    close = 100 + np.cumsum(rng.normal(0.02, 0.3, 300))
    volume = np.full(300, 1000.0)
    volume[-2] = 3000.0
    result = breakout_research(frame_from_close(close, volume), "TEST")
    assert result["status"] == "complete"
    assert result["strategy"] == "donchian_breakout_volume"
    assert result["net_of_estimated_costs"] is True
    assert result["exposure_pct"] >= 0


def test_cross_asset_momentum_ranks_multiple_assets_without_allocating():
    x = np.arange(160)
    frames = {
        "UP": frame_from_close(100 * np.exp(0.002 * x)),
        "DOWN": frame_from_close(100 * np.exp(-0.001 * x)),
    }
    result = cross_asset_momentum(frames, {"UP": "stock", "DOWN": "crypto"})
    assert result["status"] == "complete"
    assert result["ranking"][0]["symbol"] == "UP"
    assert "not a portfolio optimizer" in result["warning"]


def test_engle_granger_diagnostic_detects_synthetic_cointegration():
    rng = np.random.default_rng(9)
    n = 500
    common = np.cumsum(rng.normal(0, 0.01, n))
    noise = np.zeros(n)
    innovations = rng.normal(0, 0.01, n)
    for i in range(1, n):
        noise[i] = 0.6 * noise[i - 1] + innovations[i]
    a = frame_from_close(np.exp(4 + common + noise))
    b = frame_from_close(np.exp(4 + common))
    result = cointegration_diagnostic(a, b, "A", "B")
    assert result["status"] == "cointegrated_candidate"
    assert result["p_value"] < 0.05
    assert result["test"] == "Engle-Granger two-step ADF"


def test_historical_execution_replay_splits_market_order_across_bars():
    x = np.arange(180)
    close = 100 * np.exp(0.0005 * x + 0.002 * np.sin(x / 5))
    result = replay_execution(frame_from_close(close), "buy", 100,
                              spread_bps=4, slippage_bps=3, fee_rate=0.001)
    assert result["status"] == "filled"
    assert result["filled_quantity"] == 100
    assert result["fill_count"] >= 2
    assert result["average_fill_price"] > 0
    assert result["fees"] > 0
    assert "queue position" in result["limitations"]


def test_strategy_lab_exposes_advanced_research_sections():
    from backend.strategy_lab import strategy_lab_report
    x = np.arange(240)
    frames = {
        "A": frame_from_close(100 * np.exp(0.001 * x + 0.01 * np.sin(x / 8))),
        "B": frame_from_close(80 * np.exp(0.0008 * x + 0.01 * np.sin(x / 8 + 0.2))),
    }
    result = strategy_lab_report(frames, {"A": "stock", "B": "stock"}, max_pairs=4)
    assert "mean_reversion" in result["advanced_candidates"]
    assert "breakout" in result["advanced_candidates"]
    assert "cointegration_tests" in result
    assert result["cross_asset_momentum"]["status"] == "complete"
    assert "mean_reversion" in result["backtests"]
    assert "breakout" in result["backtests"]
