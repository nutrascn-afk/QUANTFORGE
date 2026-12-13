from backend.engine import rebase_signal, resolve_exit, calculate_position_size
from backend.strategy import Signal
from types import SimpleNamespace


def test_rebase_signal_accepts_small_drift_and_preserves_stop_distance():
    signal = Signal("TEST", "long", 100.0, 95.0, 110.0, 0.7, "TREND_EMA_RSI", "test")
    adjusted, error = rebase_signal(signal, 101.0, 3.0, max_distance_atr=0.5)
    assert error is None
    assert adjusted.price == 101.0
    assert adjusted.stop == 96.0
    assert adjusted.target == 111.0


def test_rebase_signal_rejects_price_chase():
    signal = Signal("TEST", "long", 100.0, 95.0, 110.0, 0.7, "TREND_EMA_RSI", "test")
    adjusted, error = rebase_signal(signal, 103.0, 3.0, max_distance_atr=0.5)
    assert adjusted is None
    assert "exceeds" in error


def test_shared_size_engine_never_exceeds_risk_budget():
    decision = calculate_position_size(10000, 100, 95, 0.005, 0.25, 0)
    assert decision.allowed
    assert decision.risk_amount <= 50.0 + 1e-8


def test_shared_exit_engine_uses_pessimistic_stop_first_resolution():
    position = SimpleNamespace(side="long", stop=95.0, target=110.0)
    result = resolve_exit(position, 100.0, 112.0, 94.0)
    assert result["status"] == "exit"
    assert result["reason"] == "stop"
    assert result["price"] == 95.0
