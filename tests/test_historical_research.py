import pandas as pd

from backend.historical_research import _metrics, _provider_symbol


def test_ten_year_research_uses_yahoo_crypto_pair_mapping():
    assert _provider_symbol("BTC/USD", "crypto") == "BTC-USD"
    assert _provider_symbol("AAPL", "stock") == "AAPL"
    assert _provider_symbol("EURUSD=X", "forex") == "EURUSD=X"


def test_metrics_report_return_cagr_and_drawdown():
    index = pd.date_range("2016-12-13", periods=252 * 10, freq="B", tz="UTC")
    curve = pd.Series([10000.0 + i * 2 for i in range(len(index))], index=index)
    result = _metrics(curve)
    assert result["final_equity"] > result["start_equity"]
    assert result["return_pct"] > 0
    assert result["cagr_pct"] > 0
    assert result["max_drawdown_pct"] == 0
    assert result["observations"] == len(index)


def test_metrics_capture_drawdown():
    index = pd.date_range("2020-01-01", periods=4, freq="D", tz="UTC")
    curve = pd.Series([100.0, 120.0, 90.0, 110.0], index=index)
    result = _metrics(curve)
    assert result["max_drawdown_pct"] == -25.0
