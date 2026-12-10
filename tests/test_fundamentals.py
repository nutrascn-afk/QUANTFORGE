from backend.fundamentals import get_fundamentals, normalize_fundamentals


def test_normalize_fundamentals_filters_invalid_values_and_keeps_source():
    result = normalize_fundamentals("AAPL", {
        "longName": "Apple Inc.", "sector": "Technology",
        "marketCap": 3000000000000, "trailingPE": 30.0,
        "forwardPE": 27.0, "priceToBook": 45.0,
        "dividendYield": 0.005, "profitMargins": "not available",
        "currency": "USD", "quoteType": "EQUITY",
    })
    assert result["status"] == "complete"
    assert result["company"] == "Apple Inc."
    assert result["metrics"]["trailing_pe"] == 30
    assert result["metrics"]["profit_margin"] is None
    assert result["source"] == "Yahoo Finance public company profile"


def test_fundamentals_are_explicitly_unavailable_for_non_equity_markets():
    result = get_fundamentals("BTC/USD", "crypto")
    assert result["status"] == "unsupported_market"
