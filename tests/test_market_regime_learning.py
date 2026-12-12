from types import SimpleNamespace

import pandas as pd

from backend.learning import detect_market_regime_drift


def test_market_regime_detector_flags_volatility_expansion():
    returns = [0.001 if i % 2 else -0.001 for i in range(60)]
    returns += [0.02 if i % 2 else -0.02 for i in range(20)]
    prices = [100.0]
    for value in returns:
        prices.append(prices[-1] * (1 + value))
    frame = pd.DataFrame({"close": prices})
    result = detect_market_regime_drift(frame, "BTC/USD")
    assert result["status"] == "volatility_expansion"
    assert result["volatility_ratio"] > 1.8


def test_market_regime_detector_requires_sufficient_history():
    frame = pd.DataFrame({"close": [100 + i for i in range(40)]})
    assert detect_market_regime_drift(frame)["status"] == "insufficient_data"
