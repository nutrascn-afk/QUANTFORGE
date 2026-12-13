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
