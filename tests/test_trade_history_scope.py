from backend.store import Store


def test_active_paper_account_analytics_exclude_older_audit_events(tmp_path):
    store = Store(str(tmp_path / "quantforge-test.db"))
    store.log("trade", {
        "symbol": "OLD/USD", "strategy": "OLD_STRATEGY", "side": "long",
        "pnl": -46.0, "reason": "stop",
    })
    active_trades = [
        {
            "symbol": "BTC/USD", "strategy": "MOMENTUM", "side": "long",
            "pnl": 2.5, "reason": "target", "closed_at": "2026-12-12T12:00:00Z",
        },
        {
            "symbol": "BTC/USD", "strategy": "MOMENTUM", "side": "short",
            "pnl": -1.0, "reason": "stop", "closed_at": "2026-12-12T13:00:00Z",
        },
    ]

    summary = store.daily_review_summary(trades=active_trades)
    assert summary["closed_trades"] == 2
    assert summary["net_pnl"] == 1.5
    assert summary["wins"] == 1
    assert summary["losses"] == 1

    patterns = store.pattern_memory(active_trades)
    assert len(patterns) == 1
    assert patterns[0]["symbol"] == "BTC/USD"
    assert patterns[0]["trades"] == 2
    assert patterns[0]["net_pnl"] == 1.5

    # The append-only event table remains intact as a full audit archive.
    archive_summary = store.daily_review_summary()
    assert archive_summary["closed_trades"] == 1
    assert archive_summary["net_pnl"] == -46.0
    archive_patterns = store.pattern_memory()
    assert [item["symbol"] for item in archive_patterns] == ["OLD/USD"]


def test_active_account_analytics_ignore_invalid_trade_pnl(tmp_path):
    store = Store(str(tmp_path / "quantforge-invalid.db"))
    summary = store.daily_review_summary(trades=[
        {"symbol": "BTC/USD", "strategy": "A", "pnl": 3.0},
        {"symbol": "ETH/USD", "strategy": "B", "pnl": "not-a-number"},
        {"symbol": "SOL/USD", "strategy": "C", "pnl": float("nan")},
    ])
    assert summary["closed_trades"] == 1
    assert summary["net_pnl"] == 3.0
