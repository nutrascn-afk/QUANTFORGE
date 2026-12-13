import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.paper import PaperBroker
from backend.strategy import Signal


def _broker():
    broker = PaperBroker(balance=10_000, fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("BTC/USD", "long", 100, 90, 130, 0.8, "test", "manual close identity")
    assert broker.open(signal)["opened"]
    return broker


def test_manual_close_does_not_close_reopened_same_symbol_with_old_quote(monkeypatch):
    import backend.main as main

    old_broker = _broker()
    new_broker = _broker()
    now = pd.Timestamp.now(tz="UTC").floor("min")
    index = pd.date_range(end=now, periods=100, freq="min")
    close = pd.Series(np.linspace(100.0, 106.0, len(index)), index=index)
    frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": 1000.0,
    }, index=index)

    def fetch_quote(*args, **kwargs):
        main.broker = new_broker
        return frame

    monkeypatch.setattr(main, "broker", old_broker)
    monkeypatch.setattr(main.market_data, "candles", fetch_quote)

    with pytest.raises(HTTPException) as error:
        main.close_current("BTC/USD")

    assert error.value.status_code == 409
    assert "BTC/USD" in new_broker.positions
