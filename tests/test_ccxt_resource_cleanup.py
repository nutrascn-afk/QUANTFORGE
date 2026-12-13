import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from backend.market import MarketData


class FakeExchange:
    has = {"fetchOHLCV": True, "fetchOrderBook": True}
    instances = []

    def __init__(self, config):
        self.config = config
        self.closed = False
        self.instances.append(self)

    def close(self):
        self.closed = True

    def parse_timeframe(self, timeframe):
        return 60

    def fetch_ohlcv(self, symbol, timeframe, limit=None, since=None):
        if since is None:
            start = pd.Timestamp("2026-01-01T00:00:00Z")
            return [
                [int(start.timestamp() * 1000) + i * 60_000, 100, 101, 99, 100.5, 10]
                for i in range(60)
            ][:limit]
        return [[since, 100, 101, 99, 100.5, 10]]

    def fetch_order_book(self, symbol, limit):
        return {"bids": [[100, 2]], "asks": [[101, 3]]}


@pytest.fixture(autouse=True)
def reset_exchange_instances():
    FakeExchange.instances = []


def _install_fake_ccxt(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXCHANGE", "fake")
    monkeypatch.setitem(sys.modules, "ccxt", SimpleNamespace(fake=FakeExchange))


def test_regular_crypto_candle_fetch_closes_exchange(monkeypatch):
    _install_fake_ccxt(monkeypatch)
    market = MarketData()
    monkeypatch.setattr(market, "_finalize", lambda frame, *args, **kwargs: frame)

    result = market._candles_uncached("BTC/EUR", "crypto", "1m", 60)

    assert len(result) == 60
    assert len(FakeExchange.instances) == 1
    assert FakeExchange.instances[0].closed is True


def test_regular_crypto_candle_fetch_closes_exchange_when_provider_fails(monkeypatch):
    _install_fake_ccxt(monkeypatch)

    def fail(*args, **kwargs):
        raise RuntimeError("provider failed")

    monkeypatch.setattr(FakeExchange, "fetch_ohlcv", fail)
    with pytest.raises(RuntimeError, match="provider failed"):
        MarketData()._candles_uncached("BTC/EUR", "crypto", "1m", 60)

    assert FakeExchange.instances[0].closed is True


def test_order_book_closes_exchange_after_success(monkeypatch):
    _install_fake_ccxt(monkeypatch)

    result = MarketData().order_book("BTC/USD", "crypto", 20)

    assert result["bids"]
    assert FakeExchange.instances[0].closed is True


def test_order_book_closes_exchange_when_provider_fails(monkeypatch):
    _install_fake_ccxt(monkeypatch)

    def fail(*args, **kwargs):
        raise RuntimeError("order book failed")

    monkeypatch.setattr(FakeExchange, "fetch_order_book", fail)
    with pytest.raises(RuntimeError, match="order book failed"):
        MarketData().order_book("BTC/USD", "crypto", 20)

    assert FakeExchange.instances[0].closed is True


def test_paginated_crypto_history_closes_exchange(monkeypatch):
    _install_fake_ccxt(monkeypatch)
    start = pd.Timestamp("2026-01-01T00:00:00Z")

    frame = MarketData().candles_since(
        "BTC/EUR", "crypto", "1m", since=start,
        until=start, max_bars=100,
    )

    assert len(frame) == 1
    assert FakeExchange.instances[0].closed is True
