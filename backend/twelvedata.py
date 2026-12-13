"""Optional Twelve Data OHLCV fallback. Read-only; requires TWELVE_DATA_API_KEY."""
from __future__ import annotations

import math
import re
import time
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
        # Provider messages are untrusted and may echo request parameters.
        message = re.sub(r"(?i)(api[_-]?key|apikey|token)=([^&\\s]+)",
                         r"\\1=[REDACTED]", message)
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
    params = {
        "symbol": symbol,
        "interval": INTERVALS[timeframe],
        "outputsize": min(max(int(limit), 60), 5000),
        "timezone": "UTC",
        "apikey": api_key.strip(),
    }
    response = None
    # Retry only transient transport/server/rate-limit failures. Authentication,
    # invalid symbols and other client errors fail immediately to avoid quota waste.
    for attempt in range(3):
        try:
            response = httpx.get(
                "https://api.twelvedata.com/time_series", params=params,
                timeout=timeout, follow_redirects=True,
                headers={"User-Agent": "QUANTFORGE/1.0 read-only market data"},
            )
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        delay = min(max(float(retry_after), 0.0), 4.0) if retry_after else 2 ** attempt
                    except (TypeError, ValueError):
                        delay = 2 ** attempt
                    time.sleep(delay)
                    continue
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                # httpx includes the full request URL in HTTPStatusError text.
                # The API key is a query parameter, so never propagate that URL
                # into application logs or the persistent event history.
                safe_request = httpx.Request(
                    "GET", "https://api.twelvedata.com/time_series"
                )
                safe_response = httpx.Response(
                    exc.response.status_code,
                    headers={"content-type": "application/json"},
                    request=safe_request,
                )
                raise httpx.HTTPStatusError(
                    f"Twelve Data HTTP {exc.response.status_code}",
                    request=safe_request,
                    response=safe_response,
                ) from None
            break
        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt >= 2:
                raise
            time.sleep(2 ** attempt)
    if response is None:
        raise RuntimeError("Twelve Data request failed without a response.")
    response.raise_for_status()
    frame = parse_time_series(response.json())
    return frame.tail(limit)
