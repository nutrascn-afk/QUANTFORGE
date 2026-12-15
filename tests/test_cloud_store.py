from backend.cloud_store import SupabasePersistence


class FakeResponse:
    def __init__(self, rows):
        self.rows = rows

    def raise_for_status(self):
        return None

    def json(self):
        return self.rows


class FakeClient:
    def __init__(self):
        self.calls = []
        self.data = {
            None: [
                {"id": 10, "event_key": "e10", "ts": "2026-12-13T00:00:00+00:00", "kind": "scan", "payload": {}},
                {"id": 9, "event_key": "e9", "ts": "2026-12-12T23:59:00+00:00", "kind": "position_supervision_cycle", "payload": {}},
            ],
            "eq.trade": [
                {"id": 3, "event_key": "trade-3", "ts": "2026-12-10T00:00:00+00:00", "kind": "trade", "payload": {"pnl": 2}},
                {"id": 2, "event_key": "trade-2", "ts": "2026-12-09T00:00:00+00:00", "kind": "trade", "payload": {"pnl": -1}},
            ],
            "eq.ai_daily_review": [
                {"id": 4, "event_key": "review-4", "ts": "2026-12-11T23:55:00+00:00", "kind": "ai_daily_review", "payload": {"status": "complete"}},
            ],
            "eq.ai_auto_committee_review": [],
            "eq.ai_quota_usage": [],
            "eq.portfolio_snapshot": [
                {"id": 6, "event_key": "portfolio-6", "ts": "2026-12-12T23:58:00+00:00", "kind": "portfolio_snapshot", "payload": {"equity": 10010}},
                {"id": 5, "event_key": "portfolio-5", "ts": "2026-12-12T23:57:00+00:00", "kind": "portfolio_snapshot", "payload": {"equity": 10005}},
            ],
        }

    def request(self, method, url, headers=None, params=None, **kwargs):
        self.calls.append({"method": method, "params": params, "headers": headers})
        key = (params or {}).get("kind")
        rows = self.data.get(key, [])
        start, end = map(int, headers["Range"].split("-"))
        return FakeResponse(rows[start:end + 1])


def test_load_events_bounds_recent_cache_and_preserves_critical_records():
    cloud = SupabasePersistence("https://example.supabase.co", "service-role-test")
    fake = FakeClient()
    cloud.client = fake

    events = cloud.load_events(limit=2)

    kinds = [event["kind"] for event in events]
    trade_ids = {event["event_key"] for event in events if event["kind"] == "trade"}
    assert trade_ids == {"trade-2", "trade-3"}
    assert "ai_daily_review" in kinds
    assert kinds.count("portfolio_snapshot") == 2
    assert "scan" in kinds
    assert events == sorted(events, key=lambda event: event["id"])
    assert len(fake.calls) == 6
    assert cloud.last_error is None


def test_minute_candles_are_upserted_and_loaded_for_one_provider():
    import pandas as pd

    class CandleClient:
        def __init__(self):
            self.calls = []
            self.rows = []

        def request(self, method, url, headers=None, params=None, json=None, **kwargs):
            self.calls.append({
                "method": method, "url": url, "headers": headers,
                "params": params, "json": json,
            })
            if method == "POST":
                self.rows = json
                return FakeResponse([])
            start, end = map(int, headers["Range"].split("-"))
            return FakeResponse(self.rows[start:end + 1])

    cloud = SupabasePersistence("https://example.supabase.co", "service-role-test")
    fake = CandleClient()
    cloud.client = fake
    index = pd.date_range("2026-12-15T10:00:00Z", periods=2, freq="min")
    frame = pd.DataFrame({
        "open": [100.0, 101.0], "high": [102.0, 103.0],
        "low": [99.0, 100.0], "close": [101.0, 102.0],
        "volume": [10.0, 12.0],
    }, index=index)

    saved = cloud.save_market_candles(
        "BTC/USD", "crypto", "1m", "CCXT/kraken", frame
    )
    loaded = cloud.load_market_candles(
        "BTC/USD", "crypto", "1m", "CCXT/kraken",
        since=index[0], until=index[-1], max_rows=100,
    )

    assert saved == 2
    assert len(loaded) == 2
    assert fake.calls[0]["url"].endswith("/rest/v1/quantforge_candles")
    assert fake.calls[0]["params"]["on_conflict"] == "provider,market,symbol,timeframe,ts"
    assert fake.calls[0]["headers"]["Prefer"].startswith("resolution=merge-duplicates")
    assert all(row["provider"] == "CCXT/kraken" for row in fake.rows)
    assert fake.calls[1]["params"]["provider"] == "eq.CCXT/kraken"
    assert cloud.last_candle_saved_at is not None
    assert cloud.last_candle_error is None


def test_minute_candle_persistence_rejects_invalid_ohlcv():
    import pandas as pd
    import pytest

    cloud = SupabasePersistence("https://example.supabase.co", "service-role-test")
    index = pd.date_range("2026-12-15T10:00:00Z", periods=1, freq="min")
    invalid = pd.DataFrame({
        "open": [100.0], "high": [99.0], "low": [98.0],
        "close": [101.0], "volume": [1.0],
    }, index=index)

    with pytest.raises(ValueError, match="invalid OHLCV"):
        cloud.save_market_candles(
            "BTC/USD", "crypto", "1m", "CCXT/kraken", invalid
        )


def test_minute_candle_persistence_error_is_exposed_without_raw_status_leakage():
    import httpx
    import pandas as pd
    import pytest

    class FailingClient:
        def request(self, method, url, **kwargs):
            request = httpx.Request(method, url)
            response = httpx.Response(503, request=request)
            return response

    cloud = SupabasePersistence("https://example.supabase.co", "secret")
    cloud.client = FailingClient()
    index = pd.date_range("2026-12-15T10:00:00Z", periods=1, freq="min")
    frame = pd.DataFrame({
        "open": [100.0], "high": [102.0], "low": [99.0],
        "close": [101.0], "volume": [1.0],
    }, index=index)

    with pytest.raises(httpx.HTTPStatusError):
        cloud.save_market_candles(
            "BTC/USD", "crypto", "1m", "CCXT/kraken", frame
        )

    assert cloud.status()["last_candle_error"]
    assert cloud.status()["last_error"]
