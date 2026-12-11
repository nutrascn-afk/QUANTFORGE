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
