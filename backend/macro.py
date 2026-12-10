"""Cached macro indicators from the public FRED CSV endpoint; informational only."""
from __future__ import annotations

import csv
import io
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx

SERIES = {
    "DFF": {"name": "Effective federal funds rate", "unit": "%", "frequency": "daily"},
    "DGS10": {"name": "US 10-year Treasury yield", "unit": "%", "frequency": "daily"},
    "UNRATE": {"name": "US unemployment rate", "unit": "%", "frequency": "monthly"},
    "CPIAUCSL": {"name": "US CPI index", "unit": "index", "frequency": "monthly"},
    "VIXCLS": {"name": "CBOE volatility index", "unit": "points", "frequency": "daily"},
    "DTWEXBGS": {"name": "Broad US dollar index", "unit": "index", "frequency": "daily"},
}
_cache = None
_fetched_at = 0.0


def parse_fred_csv(text, series_id):
    rows = csv.DictReader(io.StringIO(text))
    valid = []
    for row in rows:
        date = row.get("observation_date") or row.get("DATE") or row.get("observation_date")
        raw = row.get(series_id) or row.get("value") or row.get(series_id.upper())
        try:
            value = float(raw)
            if date and value == value and abs(value) != float("inf"):
                valid.append((date, value))
        except (TypeError, ValueError):
            continue
    if not valid:
        raise ValueError("No valid observations.")
    latest_date, latest = valid[-1]
    previous_date, previous = valid[-2] if len(valid) > 1 else (None, None)
    return {
        "id": series_id, **SERIES[series_id],
        "observation_date": latest_date, "value": round(latest, 4),
        "previous_date": previous_date,
        "previous_value": round(previous, 4) if previous is not None else None,
        "change": round(latest - previous, 4) if previous is not None else None,
    }


def fetch_macro_context(force=False, timeout=8.0):
    global _cache, _fetched_at
    if _cache is not None and not force and time.monotonic() - _fetched_at < 6 * 3600:
        return _cache

    def fetch_one(series_id):
        try:
            response = httpx.get(
                "https://fred.stlouisfed.org/graph/fredgraph.csv",
                params={"id": series_id}, timeout=timeout, follow_redirects=True,
                headers={"User-Agent": "QUANTFORGE/1.0 macro research"},
            )
            response.raise_for_status()
            return series_id, parse_fred_csv(response.text, series_id), None
        except Exception as exc:
            return series_id, None, {"series": series_id, "error": type(exc).__name__}

    indicators, errors = [], []
    with ThreadPoolExecutor(max_workers=min(6, len(SERIES))) as pool:
        for series_id, item, error in pool.map(fetch_one, SERIES):
            if item is not None:
                indicators.append(item)
            if error is not None:
                errors.append(error)
    result = {
        "status": "complete" if len(indicators) == len(SERIES) else "partial" if indicators else "unavailable",
        "source": "Federal Reserve Bank of St. Louis FRED public CSV",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "indicators": indicators, "errors": errors,
        "warning": "US macro observations are release-lagged and are context only. They are not a real-time economic calendar, trade signal, or verified news feed.",
    }
    _cache, _fetched_at = result, time.monotonic()
    return result
