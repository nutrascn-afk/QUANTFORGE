import sys
from types import SimpleNamespace

import pandas as pd

from backend.market import MarketData


def test_crypto_candles_since_paginates_without_gaps(monkeypatch):
    start = pd.Timestamp("2026-01-01T00:00:00Z")
    step = 60_000
    rows = [[int(start.timestamp() * 1000) + i * step,
             100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i, 10.0]
            for i in range(1500)]
    calls = []

    class FakeExchange:
        has = {"fetchOHLCV": True}
        def __init__(self, config):
            self.config = config
        def parse_timeframe(self, timeframe):
            assert timeframe == "1m"
            return 60
        def fetch_ohlcv(self, symbol, timeframe, since, limit):
            calls.append((since, limit))
            available = [row for row in rows if row[0] >= since]
            return available[:limit]

    monkeypatch.setenv("CRYPTO_EXCHANGE", "fake")
    monkeypatch.setitem(sys.modules, "ccxt", SimpleNamespace(fake=FakeExchange))
    frame = MarketData().candles_since("BTC/USD", "crypto", "1m",
        since=start, until=start + pd.Timedelta(minutes=1499), max_bars=2000)

    assert len(frame) == 1500
    assert frame.index.is_monotonic_increasing
    assert frame.index[0] == start
    assert frame.index[-1] == start + pd.Timedelta(minutes=1499)
    assert len(calls) == 2
    assert calls[0][1] == 1000
    assert calls[1][0] > calls[0][0]


def test_candles_since_rejects_unbounded_or_invalid_requests():
    market = MarketData()
    try:
        market.candles_since("BTC/USD", since=None)
    except ValueError as exc:
        assert "since is required" in str(exc)
    else:
        raise AssertionError("missing since must be rejected")
    try:
        market.candles_since("BTC/USD", since="2026-01-01T00:00:00Z", max_bars=60000)
    except ValueError as exc:
        assert "max_bars" in str(exc)
    else:
        raise AssertionError("excessive max_bars must be rejected")

def test_incremental_history_accepts_fewer_than_sixty_valid_bars(monkeypatch):
    start = pd.Timestamp("2026-01-01T00:00:00Z")
    rows = [[int(start.timestamp() * 1000) + i * 60_000,
             100.0, 101.0, 99.0, 100.5, 10.0] for i in range(5)]

    class FakeExchange:
        has = {"fetchOHLCV": True}
        def __init__(self, config):
            pass
        def parse_timeframe(self, timeframe):
            return 60
        def fetch_ohlcv(self, symbol, timeframe, since, limit):
            return [row for row in rows if row[0] >= since][:limit]

    monkeypatch.setenv("CRYPTO_EXCHANGE", "fake")
    monkeypatch.setitem(sys.modules, "ccxt", SimpleNamespace(fake=FakeExchange))
    frame = MarketData().candles_since("BTC/USD", "crypto", "1m",
        since=start, until=start + pd.Timedelta(minutes=4), max_bars=100)
    assert len(frame) == 5
    assert frame.index.is_monotonic_increasing
