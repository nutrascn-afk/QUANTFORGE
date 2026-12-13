import numpy as np
import pandas as pd

from backend.portfolio_budget import dynamic_risk_budget


def frame(volatility, phase=0.0, n=240):
    x = np.arange(n)
    returns = volatility * np.sin(x / 5 + phase)
    close = 100 * np.cumprod(1 + returns)
    index = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"close": close}, index=index)


def test_volatility_is_not_haircut_twice_by_portfolio_budget():
    frames = {"calm": frame(0.001), "volatile": frame(0.01, phase=1.1)}
    calm = dynamic_risk_budget(frames, "calm")
    volatile = dynamic_risk_budget(frames, "volatile")
    assert calm["status"] == "complete"
    assert volatile["status"] == "complete"
    assert calm["risk_scale"] == 1.0
    assert volatile["risk_scale"] == 1.0
    assert volatile["volatility_scale"] == 1.0
    assert "correlation-only" in volatile["method"].lower()


def test_high_correlation_to_held_position_reduces_risk_budget():
    base = frame(0.003)
    frames = {"new": base, "held": base.copy()}
    result = dynamic_risk_budget(frames, "new", {"held": object()})
    assert result["status"] == "complete"
    assert result["correlation_scale"] == 0.25
    assert result["risk_scale"] <= 0.25


def test_insufficient_history_blocks_new_risk():
    result = dynamic_risk_budget({"short": frame(0.001, n=40)}, "short")
    assert result["status"] == "insufficient_data"
    assert result["risk_scale"] == 0.0


def test_budget_never_exceeds_one():
    frames = {"a": frame(0.001), "b": frame(0.002, phase=1.2)}
    for symbol in frames:
        assert 0 <= dynamic_risk_budget(frames, symbol)["risk_scale"] <= 1
