import numpy as np
import pandas as pd

from backend.quant_research import predictive_direction_model
from backend.ai_intelligence import evaluate_forecast_history


def synthetic_market_frame(n=700):
    rng = np.random.default_rng(42)
    returns = rng.normal(0.00015, 0.006, n)
    returns += 0.0008 * np.sin(np.arange(n) / 35)
    close = 100 * np.exp(np.cumsum(returns))
    spread = close * rng.uniform(0.001, 0.009, n)
    index = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame({
        "open": close * (1 - returns / 3),
        "high": close + spread,
        "low": close - spread,
        "close": close,
        "volume": rng.lognormal(7, 0.35, n),
    }, index=index)


def test_predictive_forecast_has_purged_chronology_uncertainty_and_invalidation():
    result = predictive_direction_model(synthetic_market_frame(), horizon=5)
    assert result["status"] == "complete"
    assert result["purged_bars_per_boundary"] == 5
    assert result["train_samples"] + result["calibration_samples"] + result["test_samples"] + 10 == result["sample_size"]
    assert result["test_samples"] >= 30
    assert 0 <= result["probability_up"] <= 1
    assert result["return_interval_pct"]["q10"] <= result["return_interval_pct"]["q90"]
    assert result["forecast_price_interval"]["q10"] <= result["forecast_price_interval"]["q90"]
    assert result["forecast_price_reference"] > 0
    assert result["invalidation"]["price"] > 0
    if result["invalidation"]["side"] == "below":
        assert result["invalidation"]["price"] < result["forecast_price_reference"]
    else:
        assert result["invalidation"]["price"] > result["forecast_price_reference"]
    assert result["uncertainty"]["label"] in {"contained", "moderate", "high"}
    assert result["forecast_quality"] in {"supported_oos", "experimental_only"}
    assert result["technical_context"]["breakout_20"] in {"up", "down", "none"}


def test_production_forecast_evaluation_scores_return_error_and_interval_coverage():
    events = [
        {"kind": "predictive_forecast_resolved", "payload": {
            "probability_up": 0.8, "actual_up": True, "brier_score": 0.04,
            "correct_direction": True, "market": "crypto",
            "actual_return_pct": 1.5, "absolute_return_error_pct": 0.5,
            "interval_covered": True,
        }},
        {"kind": "predictive_forecast_resolved", "payload": {
            "probability_up": 0.3, "actual_up": False, "brier_score": 0.09,
            "correct_direction": True, "market": "crypto",
            "actual_return_pct": -1.0, "absolute_return_error_pct": 1.0,
            "interval_covered": False,
        }},
    ]
    result = evaluate_forecast_history(events)
    assert result["resolved_forecasts"] == 2
    assert result["mean_absolute_return_error_pct"] == 0.75
    assert result["q10_q90_interval_coverage"] == 0.5
    assert result["by_market"]["crypto"]["count"] == 2
