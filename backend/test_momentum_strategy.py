import numpy as np
import pandas as pd

from backend.strategies import momentum_signal


def _frame(values):
    close = np.asarray(values, dtype=float)
    return pd.DataFrame({
        "open": close,
        "high": close + 1.0,
        "low": close - 1.0,
        "close": close,
        "volume": np.full(len(close), 100.0),
    })


def test_momentum_signal_detects_aligned_uptrend():
    frame = _frame(np.linspace(100.0, 130.0, 100))
    signal = momentum_signal(frame, "TEST/USD")

    assert signal is not None
    assert signal.side == "long"
    assert signal.strategy == "MOMENTUM_ROC_EMA"
    assert signal.stop < signal.price < signal.target


def test_momentum_signal_detects_aligned_downtrend():
    frame = _frame(np.linspace(130.0, 100.0, 100))
    signal = momentum_signal(frame, "TEST/USD")

    assert signal is not None
    assert signal.side == "short"
    assert signal.strategy == "MOMENTUM_ROC_EMA"
    assert signal.target < signal.price < signal.stop


def test_momentum_signal_rejects_insufficient_history():
    frame = _frame(np.linspace(100.0, 105.0, 60))

    assert momentum_signal(frame, "TEST/USD") is None
