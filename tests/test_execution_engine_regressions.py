from datetime import datetime, timedelta, timezone

from backend.paper import PaperBroker
from backend.strategy import Signal
from backend.quant_research import risk_throttle


def sample_signal():
    return Signal("TEST", "long", 100.0, 95.0, 110.0, 0.7, "TREND_EMA_RSI", "test")


def test_consumed_signal_key_survives_restart_and_blocks_reentry():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    assert broker.open(sample_signal(), signal_key="TEST|1h|2026-01-01T10:00Z|TREND_EMA_RSI|long")["opened"]
    snapshot = broker.export_state()
    restored = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    restored.restore_state(snapshot)
    # Close first: idempotency must still apply after a stop/target/manual exit.
    assert restored.close("TEST", 105.0)["closed"]
    duplicate = restored.open(sample_signal(), signal_key="TEST|1h|2026-01-01T10:00Z|TREND_EMA_RSI|long")
    assert duplicate["opened"] is False
    assert "already consumed" in duplicate["reason"]


def test_five_loss_cooldown_expires_and_risk_recovers_conservatively():
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    losses = [{"pnl": -1.0, "closed_at": old} for _ in range(5)]
    result = risk_throttle({"volatility_regime": "stable"}, {"anomaly": False},
                           {"level": "normal"}, losses)
    assert result["risk_multiplier"] == 0.25
    assert result["loss_streak"] == 5


def test_five_loss_cooldown_blocks_for_24_hours():
    recent = datetime.now(timezone.utc).isoformat()
    losses = [{"pnl": -1.0, "closed_at": recent} for _ in range(5)]
    result = risk_throttle({"volatility_regime": "stable"}, {"anomaly": False},
                           {"level": "normal"}, losses)
    assert result["risk_multiplier"] == 0.0
    assert result["cooldown_remaining_seconds"] > 0



def test_drawdown_lock_requires_explicit_acknowledgement_and_safe_recovery():
    broker = PaperBroker(balance=10000, fee_rate=0, spread_bps=0, slippage_bps=0)
    broker.cash = 9000.0
    broker._check_limits()
    assert broker.lock_reason == "Daily loss limit reached."

    # The daily lock remains latched until the next UTC day.
    broker.day = datetime.now(timezone.utc).date() - timedelta(days=1)
    broker._check_limits()
    assert broker.lock_reason == "Maximum drawdown reached."

    # Even a strong recovery does not silently clear the hard drawdown lock.
    broker.cash = 9300.0
    broker._check_limits()
    assert broker.lock_reason == "Maximum drawdown reached."

    denied = broker.release_drawdown_lock(acknowledged=False)
    assert denied["released"] is False
    released = broker.release_drawdown_lock(acknowledged=True)
    assert released["released"] is True
    assert broker.lock_reason is None
    assert broker.peak_equity == 10000.0
    assert broker.max_drawdown == 0.10


def test_drawdown_lock_cannot_be_released_with_open_positions():
    broker = PaperBroker(balance=10000, fee_rate=0, spread_bps=0, slippage_bps=0)
    assert broker.open(sample_signal())["opened"] is True
    broker.lock_reason = "Maximum drawdown reached."
    result = broker.release_drawdown_lock(acknowledged=True)
    assert result["released"] is False
    assert "Close all paper positions" in result["reason"]
    assert broker.lock_reason == "Maximum drawdown reached."


def test_five_loss_cooldown_uses_simulated_time_in_backtests():
    losses = [
        {"pnl": -1.0, "closed_at": "2025-01-01T00:00:00+00:00"}
        for _ in range(5)
    ]
    still_blocked = risk_throttle(
        {"volatility_regime": "stable"}, {"anomaly": False},
        {"level": "normal"}, losses,
        now=datetime.fromisoformat("2025-01-01T23:00:00+00:00"),
    )
    recovered = risk_throttle(
        {"volatility_regime": "stable"}, {"anomaly": False},
        {"level": "normal"}, losses,
        now=datetime.fromisoformat("2025-01-02T01:00:00+00:00"),
    )
    assert still_blocked["risk_multiplier"] == 0.0
    assert recovered["risk_multiplier"] == 0.25
