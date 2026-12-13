import numpy as np
import pandas as pd

from backend import backtest
from backend.quant_research import walk_forward_validation


def test_walk_forward_uses_prior_history_for_indicator_warmup(monkeypatch):
    length = 300
    close = 100 + np.linspace(0, 12, length)
    frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": np.full(length, 1000.0),
    }, index=pd.date_range("2025-01-01", periods=length, freq="h", tz="UTC"))
    calls = []

    def fake_backtest(history, *args, evaluation_start=0, **kwargs):
        calls.append((len(history), evaluation_start, len(history) - evaluation_start))
        return {"return_pct": 1.0, "trades": 2, "win_rate": 0.5, "max_drawdown": 0.02}

    monkeypatch.setattr(backtest, "run_backtest", fake_backtest)
    result = walk_forward_validation(
        frame, {"long_only": True, "evaluation_start": 0}, folds=2
    )

    assert result["status"] == "complete"
    assert calls == [(200, 100, 100), (300, 200, 100)]
    assert [fold["warmup_bars"] for fold in result["folds"]] == [100, 200]
    assert [fold["bars"] for fold in result["folds"]] == [100, 100]
    assert result["folds"][0]["oos_start"] == str(frame.index[100])
    assert "prior history" in result["evaluation"]


def test_walk_forward_does_not_run_on_short_history():
    frame = pd.DataFrame({"close": np.arange(100, dtype=float) + 1})
    assert walk_forward_validation(frame, {}) == {"status": "insufficient_data", "folds": []}
