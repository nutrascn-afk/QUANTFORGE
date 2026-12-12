from types import SimpleNamespace

from backend.portfolio_management import build_portfolio_capital_report


def position(symbol, side, quantity, entry, stop, margin):
    return SimpleNamespace(
        symbol=symbol, side=side, quantity=quantity, entry=entry,
        stop=stop, margin=margin,
    )


def test_empty_portfolio_reports_full_exposure_headroom():
    report = build_portfolio_capital_report([], {}, 10000, 10000, 10000, 0.25)
    assert report["status"] == "complete"
    assert report["gross_exposure"] == 0
    assert report["exposure_headroom"] == 2500
    assert report["stop_risk_amount"] == 0
    assert report["allocations"] == []


def test_capital_report_groups_markets_and_calculates_stop_risk():
    positions = [
        position("BTC/USD", "long", 0.1, 50000, 48000, 5000),
        position("EURUSD=X", "short", 10000, 1.1, 1.12, 11000),
    ]
    report = build_portfolio_capital_report(
        positions, {"BTC/USD": 51000, "EURUSD=X": 1.09},
        equity=20000, cash=3900, initial_balance=20000, max_exposure=0.5,
        market_by_symbol={"BTC/USD": "crypto", "EURUSD=X": "forex"},
    )
    assert report["gross_exposure"] == 16000
    assert report["net_exposure"] == -5800
    assert report["stop_risk_amount"] == 400
    assert report["margin_used"] == 16000
    assert report["by_market"]["crypto"]["gross_exposure"] == 5100
    assert report["by_market"]["forex"]["gross_exposure"] == 10900
    assert len(report["allocations"]) == 2


def test_exposure_headroom_never_goes_negative_and_flags_cap_breach():
    positions = [position("A", "long", 10, 100, 90, 1000)]
    report = build_portfolio_capital_report(
        positions, {"A": 110}, equity=1000, cash=0,
        initial_balance=1000, max_exposure=0.25,
    )
    assert report["gross_exposure"] == 1100
    assert report["exposure_headroom"] == 0
    assert any("above" in warning for warning in report["warnings"])


def test_invalid_equity_fails_closed():
    report = build_portfolio_capital_report([], {}, float("nan"), 100, 100, 0.25)
    assert report["status"] == "invalid_data"
    assert report["gross_exposure"] is None
