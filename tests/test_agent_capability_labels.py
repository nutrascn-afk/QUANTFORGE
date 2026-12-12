from backend.main import AGENT_ROSTER
from backend.market import MarketData


def test_liquidity_and_execution_roster_do_not_claim_order_book_for_all_markets():
    roster = {agent_id: mode for agent_id, _name, mode in AGENT_ROSTER}

    assert roster["liquidity"] == "ohlcv_proxy_plus_crypto_order_book_depth_when_available"
    assert roster["execution_quality"] == (
        "crypto_top_of_book_when_available_else_configured_paper_cost_estimate"
    )


def test_configured_order_book_provider_rejects_non_crypto_categories():
    market_data = MarketData()

    for market in ("forex", "stock", "etf", "commodity", "index"):
        try:
            market_data.order_book("TEST", market, 20)
        except ValueError as exc:
            assert "not available" in str(exc)
        else:
            raise AssertionError(f"Unexpected order-book support advertised for {market}")
