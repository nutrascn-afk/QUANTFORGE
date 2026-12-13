import pandas as pd

from backend import historical_research as research


def test_historical_universe_covers_six_markets_and_56_configured_symbols():
    universe = research.historical_universe()
    assert set(universe) == {"crypto", "forex", "stock", "etf", "commodity", "index"}
    assert sum(len(symbols) for symbols in universe.values()) == 56


def test_crypto_symbols_are_mapped_to_yahoo_tickers():
    assert research._yahoo_symbol("BTC/USD", "crypto") == "BTC-USD"
    assert research._yahoo_symbol("ETH/USD", "crypto") == "ETH-USD"
    assert research._yahoo_symbol("AAPL", "stock") == "AAPL"


def test_unknown_job_returns_none():
    assert research.historical_job_status("not-a-real-job") is None


def test_metric_rejects_non_finite_values():
    assert research._metric(float("nan")) is None
    assert research._metric(float("inf")) is None
    assert research._metric(1.234567) == 1.2346
