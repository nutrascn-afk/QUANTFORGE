import asyncio

import pytest

from backend.ai import daily_review
from backend.store import Store


def test_daily_review_summary_aggregates_only_closed_paper_trades(tmp_path):
    store = Store(str(tmp_path / "events.db"))
    store.log("trade", {"symbol": "BTC/USD", "strategy": "TREND", "side": "long", "pnl": 12.5})
    store.log("trade", {"symbol": "ETH/USD", "strategy": "BREAKOUT", "side": "short", "pnl": -2.5})
    store.log("signal", {"symbol": "SOL/USD"})

    summary = store.daily_review_summary()

    assert summary["closed_trades"] == 2
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["net_pnl"] == 10.0
    assert summary["profit_factor"] == 5.0
    assert summary["by_strategy"]["TREND"]["trades"] == 1
    assert len(summary["recent_trades"]) == 2
    assert "warning" in summary


def test_daily_review_requires_api_key():
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        asyncio.run(daily_review({"closed_trades": 0}, ""))
