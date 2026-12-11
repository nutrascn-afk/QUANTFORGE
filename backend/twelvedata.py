"""Optional Twelve Data OHLCV fallback. Read-only; requires TWELVE_DATA_API_KEY."""
from __future__ import annotations

import math
import pandas as pd
import httpx

INTERVALS = {
    "1m": "1min", "5m": "5min", "15m": "15min",
    "30m": "30min", "1h": "1h", "4h": "4h", "1d": "1day",
}


def parse_time_series(payload: dict) -> pd.DataFrame:
    """Normalize Twelve Data's newest-first JSON values into UTC OHLCV rows."""
    if not isinstance(payload, dict):
        raise ValueError("Twelve Data returned an invalid response.")
    if payload.get("status") == "error":
        message = str(payload.get("message") or "provider rejected the request")
        raise RuntimeError("Twelve Data: " + message[:180])
    values = payload.get("values")
    if not isinstance(values, list) or not values:
        raise ValueError("Twelve Data returned no candle values.")
    rows = []
    for item in values:
        if not isinstance(item, dict):
            continue
        try:
            stamp = pd.to_datetime(item.get("datetime"), utc=True, errors="raise")
            row = {
                "timestamp": stamp,
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item.get("volume") or 0),
            }
            if not all(math.isfinite(row[key]) for key in ("open", "high", "low", "close", "volume")):
                continue
            rows.append(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if not rows:
        raise ValueError("Twelve Data returned no valid OHLCV rows.")
    frame = pd.DataFrame(rows).set_index("timestamp").sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    frame.attrs["provider"] = "Twelve Data"
    return frame


def fetch_candles(symbol: str, timeframe: str, limit: int, api_key: str, timeout: float = 12.0) -> pd.DataFrame:
    if timeframe not in INTERVALS:
        raise ValueError(f"Twelve Data does not support timeframe {timeframe}.")
    if not api_key or not api_key.strip():
        raise ValueError("TWELVE_DATA_API_KEY is not configured.")
    response = httpx.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": symbol,
            "interval": INTERVALS[timeframe],
            "outputsize": min(max(int(limit), 60), 5000),
            "timezone": "UTC",
            "apikey": api_key.strip(),
        },
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": "QUANTFORGE/1.0 read-only market data"},
    )
    response.raise_for_status()
    frame = parse_time_series(response.json())
    return frame.tail(limit)
