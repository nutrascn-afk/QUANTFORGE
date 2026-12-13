import pandas as pd
import pytest

from backend.twelvedata import parse_time_series


def test_twelve_data_payload_is_normalized_to_ascending_utc_ohlcv():
    payload = {
        "meta": {"symbol": "EUR/USD"},
        "values": [
            {"datetime": "2025-01-02 02:00:00", "open": "1.03", "high": "1.04",
             "low": "1.02", "close": "1.035"},
            {"datetime": "2025-01-02 01:00:00", "open": "1.01", "high": "1.04",
             "low": "1.00", "close": "1.03"},
        ],
    }
    frame = parse_time_series(payload)
    assert list(frame.columns) == ["open", "high", "low", "close", "volume"]
    assert frame.index.is_monotonic_increasing
    assert str(frame.index.tz) == "UTC"
    assert frame.iloc[0].close == 1.03
    assert frame.iloc[0].volume == 0
    assert frame.attrs["provider"] == "Twelve Data"


def test_twelve_data_provider_errors_are_reported_without_fabricated_rows():
    with pytest.raises(RuntimeError, match="Twelve Data"):
        parse_time_series({"status": "error", "message": "Invalid API key"})


def test_twelve_data_empty_payload_is_rejected():
    with pytest.raises(ValueError):
        parse_time_series({"values": []})


def test_twelve_data_invalid_rows_are_skipped():
    payload = {"values": [
        {"datetime": "2025-01-02", "open": "bad", "high": "1", "low": "1",
         "close": "1", "volume": "0"},
    ]}
    with pytest.raises(ValueError):
        parse_time_series(payload)


def test_twelve_data_retries_transient_server_error(monkeypatch):
    import httpx
    import backend.twelvedata as provider

    calls = []
    payload = {"values": [
        {"datetime": "2025-01-02 01:00:00", "open": "1.01", "high": "1.04",
         "low": "1.00", "close": "1.03", "volume": "10"},
    ]}

    def fake_get(*args, **kwargs):
        calls.append(1)
        request = httpx.Request("GET", "https://api.twelvedata.com/time_series")
        if len(calls) == 1:
            return httpx.Response(503, request=request)
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    monkeypatch.setattr(provider.time, "sleep", lambda delay: None)
    frame = provider.fetch_candles("EUR/USD", "1h", 60, "test-key")

    assert len(calls) == 2
    assert frame.iloc[-1].close == 1.03


def test_twelve_data_does_not_retry_permanent_client_errors(monkeypatch):
    import httpx
    import backend.twelvedata as provider

    calls = []

    def fake_get(*args, **kwargs):
        calls.append(1)
        request = httpx.Request("GET", "https://api.twelvedata.com/time_series")
        return httpx.Response(401, request=request)

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    with pytest.raises(httpx.HTTPStatusError):
        provider.fetch_candles("EUR/USD", "1h", 60, "test-key")

    assert len(calls) == 1


def test_twelve_data_http_errors_never_expose_query_api_key(monkeypatch):
    import httpx
    import backend.twelvedata as provider

    def fake_get(*args, **kwargs):
        request = httpx.Request(
            "GET",
            "https://api.twelvedata.com/time_series?symbol=ZC%3DF&apikey=private-test-key",
        )
        return httpx.Response(404, request=request)

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        provider.fetch_candles("ZC=F", "1h", 60, "private-test-key")

    assert "private-test-key" not in str(caught.value)
    assert "Twelve Data HTTP 404" in str(caught.value)


def test_twelve_data_error_payload_redacts_credentials():
    with pytest.raises(RuntimeError) as caught:
        parse_time_series({
            "status": "error",
            "message": "Invalid request apikey=private-test-key",
        })
    assert "private-test-key" not in str(caught.value)
    assert "[REDACTED]" in str(caught.value)
