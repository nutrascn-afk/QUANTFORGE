import pandas as pd
import pytest

from backend.market import MarketData


def _frame():
    index = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {"open": [1, 2, 3], "high": [2, 3, 4], "low": [0, 1, 2],
         "close": [1.5, 2.5, 3.5], "volume": [10, 10, 10]},
        index=index,
    )
    frame.attrs["provider"] = "test-provider"
    return frame


def test_market_data_cache_reuses_fresh_frame_without_mutating_cached_copy(monkeypatch):
    market = MarketData()
    calls = []

    def fetch(symbol, asset_market, timeframe, limit):
        calls.append(symbol)
        return _frame()

    monkeypatch.setattr(market, "_candles_uncached", fetch)
    first = market.candles("BTC/USD", "crypto", "1h", 60)
    first.iloc[0, 0] = 999
    second = market.candles("BTC/USD", "crypto", "1h", 60)

    assert calls == ["BTC/USD"]
    assert second.iloc[0, 0] == 1
    assert second.attrs["cache_hit"] is True
    assert second.attrs["provider"] == "test-provider"
    assert market.cache_status()["cache_hits"] == 1


def test_market_data_cache_expires_without_serving_stale_candles(monkeypatch):
    market = MarketData()
    now = [100.0]
    calls = []

    monkeypatch.setattr("backend.market.time.monotonic", lambda: now[0])

    def fetch(symbol, asset_market, timeframe, limit):
        calls.append(now[0])
        return _frame()

    monkeypatch.setattr(market, "_candles_uncached", fetch)
    market.candles("BTC/USD", "crypto", "1m", 60)
    now[0] += MarketData.CACHE_TTL_SECONDS["1m"] + 1
    refreshed = market.candles("BTC/USD", "crypto", "1m", 60)

    assert len(calls) == 2
    assert refreshed.attrs["cache_hit"] is False
    assert market.cache_status()["cache_entries"] == 1


def test_market_data_failure_is_recorded_and_not_cached(monkeypatch):
    market = MarketData()
    calls = []

    def fail(*args):
        calls.append(1)
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(market, "_candles_uncached", fail)
    with pytest.raises(RuntimeError):
        market.candles("BTC/USD", "crypto", "1h", 60)
    with pytest.raises(RuntimeError):
        market.candles("BTC/USD", "crypto", "1h", 60)

    status = market.cache_status()
    assert len(calls) == 2
    assert status["provider_failures"] == 2
    assert status["cache_entries"] == 0
    assert status["last_error"] == "provider unavailable"


def test_market_data_cache_enforces_memory_budget(monkeypatch):
    market = MarketData()
    market.CACHE_MAX_BYTES = 1
    monkeypatch.setattr(market, "_candles_uncached", lambda *args: _frame())

    # The fetched frame is returned to the caller but is not retained when it
    # would exceed the cache's byte budget.
    result = market.candles("BTC/USD", "crypto", "1h", 60)

    assert len(result) == 3
    status = market.cache_status()
    assert status["cache_entries"] == 0
    assert status["cache_bytes"] == 0
    assert status["cache_max_bytes"] == 1
