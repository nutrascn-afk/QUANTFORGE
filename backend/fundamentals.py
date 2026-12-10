"""On-demand stock and ETF fundamentals via Yahoo Finance; cached and research-only."""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

_cache = {}


def _number(value):
    try:
        result = float(value)
        return round(result, 6) if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def normalize_fundamentals(symbol, info):
    fields = {
        "market_cap": "marketCap", "trailing_pe": "trailingPE",
        "forward_pe": "forwardPE", "price_to_book": "priceToBook",
        "dividend_yield": "dividendYield", "profit_margin": "profitMargins",
        "revenue_growth": "revenueGrowth", "debt_to_equity": "debtToEquity",
        "current_ratio": "currentRatio", "return_on_equity": "returnOnEquity",
        "beta": "beta",
    }
    metrics = {name: _number(info.get(source)) for name, source in fields.items()}
    available = sum(value is not None for value in metrics.values())
    if not available:
        return {"status": "unavailable", "symbol": symbol,
                "note": "Yahoo Finance did not provide usable fundamentals for this instrument."}
    return {
        "status": "complete" if available >= 5 else "partial",
        "symbol": symbol, "company": info.get("longName") or info.get("shortName"),
        "sector": info.get("sector"), "industry": info.get("industry"),
        "currency": info.get("currency"), "quote_type": info.get("quoteType"),
        "metrics": metrics, "available_metrics": available,
        "source": "Yahoo Finance public company profile",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "warning": "Fundamental fields can be missing, delayed or stale; this snapshot is research context, not a valuation or trading recommendation.",
    }


def get_fundamentals(symbol, market, ttl_seconds=86400):
    if market not in {"stock", "etf"}:
        return {"status": "unsupported_market", "symbol": symbol,
                "note": "Fundamental profiles are available only for stock and ETF instruments."}
    key = (market, symbol)
    cached = _cache.get(key)
    if cached:
        cached_ttl = ttl_seconds if cached[1].get("status") in {"complete", "partial"} else min(ttl_seconds, 300)
        if time.monotonic() - cached[0] < cached_ttl:
            return cached[1]
    try:
        import yfinance as yf
        info = yf.Ticker(symbol).get_info()
        result = normalize_fundamentals(symbol, info or {})
    except Exception as exc:
        result = {"status": "unavailable", "symbol": symbol,
                  "error": type(exc).__name__,
                  "note": "Yahoo Finance fundamentals are temporarily unavailable."}
    _cache[key] = (time.monotonic(), result)
    return result
