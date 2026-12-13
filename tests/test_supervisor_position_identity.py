import pandas as pd

from backend.paper import PaperBroker
from backend.strategy import Signal


def _broker():
    broker = PaperBroker(balance=10_000, fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("BTC/USD", "long", 100, 90, 105, 0.8, "test", "supervisor identity")
    assert broker.open(signal)["opened"]
    return broker


def test_supervisor_does_not_apply_old_pending_bars_to_reopened_same_symbol(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone, timedelta

    old_broker = _broker()
    frame_end = pd.Timestamp.now(tz="UTC").floor("min")
    frame_index = pd.date_range(end=frame_end, periods=100, freq="min")
    close = pd.Series(range(100, 200), index=frame_index, dtype=float)
    frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": 1000.0,
    }, index=frame_index)
    old_broker.positions["BTC/USD"].opened_at = frame.index[-6].isoformat()
    old_broker.positions["BTC/USD"].last_processed_bar = frame.index[-6].isoformat()

    new_broker = _broker()
    # This position was opened after the old snapshot's pending history.
    new_broker.positions["BTC/USD"].opened_at = frame.index[-1].isoformat()
    new_position = new_broker.positions["BTC/USD"]

    def fetch_history(*args, **kwargs):
        main.broker = new_broker
        return frame

    monkeypatch.setattr(main, "broker", old_broker)
    monkeypatch.setattr(main.market_data, "candles_since", fetch_history)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)
    monkeypatch.setattr(main, "notify", lambda *args: {"sent": False})
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)

    result = main.supervise_open_positions_once()

    assert result["closed"] == 0
    assert main.broker.positions["BTC/USD"] is new_position
    assert new_position.opened_at == frame.index[-1].isoformat()
