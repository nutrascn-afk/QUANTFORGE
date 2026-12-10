import numpy as np
import pandas as pd

from backend.risk_engine import portfolio_risk_report
from backend.strategy_lab import (
    adaptive_grid_plan, momentum_candidate, pairs_reversion_candidate,
)


def make_frame(n=180, drift=0.001, phase=0.0):
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    x = np.arange(n)
    close = 100 * np.exp(drift * x + 0.008 * np.sin(x / 7 + phase))
    return pd.DataFrame({
        "open": close * 0.999, "high": close * 1.004,
        "low": close * 0.996, "close": close,
        "volume": np.full(n, 1000.0),
    }, index=idx)


def test_portfolio_risk_report_handles_empty_portfolio():
    result = portfolio_risk_report([], {}, {}, 10000, 10000)
    assert result["status"] == "no_open_positions"
    assert result["historical_var_95"] is None
    assert result["gross_exposure"] == 0


def test_portfolio_risk_report_calculates_var_es_and_concentration():
    frames = {"A": make_frame(), "B": make_frame(drift=-0.0002, phase=1.2)}
    positions = [
        {"symbol": "A", "side": "long", "quantity": 10, "entry": 100},
        {"symbol": "B", "side": "short", "quantity": 5, "entry": 100},
    ]
    result = portfolio_risk_report(
        positions, {"A": 110, "B": 95}, frames, 10000, 10000,
        market_by_symbol={"A": "stock", "B": "stock"},
        max_exposure=0.25, peak_equity=10000,
    )
    assert result["status"] == "historical_risk"
    assert result["observations"] >= 60
    assert result["historical_var_95"] is not None
    assert result["historical_es_95"] is not None
    assert result["historical_var_99"] is None
    assert result["var_99_minimum_observations"] == 250
    assert result["worst_observed_one_bar_loss"] is not None
    assert result["return_horizon"].startswith("One source candle")
    assert result["bar_intervals"]["A"] == "0 days 01:00:00"
    assert result["symbol_concentration_hhi"] > 0
    assert result["market_exposure"]["stock"]["notional"] == 1575


def test_risk_report_is_explicit_when_history_is_not_aligned():
    result = portfolio_risk_report(
        [{"symbol": "A", "side": "long", "quantity": 1, "entry": 100}],
        {"A": 100}, {"A": make_frame(40)}, 10000, 10000,
    )
    assert result["status"] == "exposure_only"
    assert result["historical_es_99"] is None
    assert any("60 aligned" in warning for warning in result["warnings"])


def test_momentum_candidate_and_grid_are_research_only():
    frame = make_frame(drift=0.002)
    momentum = momentum_candidate(frame, "A")
    grid = adaptive_grid_plan(frame, "A")
    assert momentum["status"] == "candidate"
    assert momentum["side"] == "long"
    assert grid["status"] == "indicative_plan"
    assert len(grid["levels"]) == 7
    assert "not routed" in momentum["warning"]


def test_pairs_candidate_requires_aligned_history_and_discloses_limits():
    a = make_frame(drift=0.0005)
    b = make_frame(drift=0.0004, phase=0.5)
    result = pairs_reversion_candidate(a, b, "A", "B")
    assert result["status"] in {"candidate", "no_signal"}
    assert result["observations"] >= 80
    assert "cointegration" in result["warning"]


def test_yahoo_4h_requests_hourly_data_and_resamples_ohlcv():
    from backend.market import _resample_ohlcv, _yahoo_interval
    frame = make_frame(240)
    hourly = _resample_ohlcv(frame, "4h")
    assert _yahoo_interval("4h") == "60m"
    assert 60 <= len(hourly) < len(frame)
    assert {"open", "high", "low", "close", "volume"} <= set(hourly.columns)
    from backend.market import MarketData
    market_data = MarketData()
    native_four_hour = market_data._finalize(frame, "4h", 300, resample_4h=False)
    yahoo_four_hour = market_data._finalize(frame, "4h", 300, resample_4h=True)
    assert len(native_four_hour) == len(frame)
    assert len(yahoo_four_hour) < len(native_four_hour)


def test_portfolio_snapshots_are_persisted_and_returned_chronologically(tmp_path):
    from backend.store import Store
    store = Store(str(tmp_path / "events.db"))
    store.log("portfolio_snapshot", {"equity": 10100, "cash": 9500, "drawdown": 0.01, "open_positions": 1})
    store.log("portfolio_snapshot", {"equity": 9900, "cash": 9300, "drawdown": 0.03, "open_positions": 2})
    history = store.portfolio_history(10)
    assert len(history) == 2
    assert history[0]["equity"] == 10100
    assert history[1]["equity"] == 9900
    latest = store.last_event("portfolio_snapshot")
    assert latest is not None
    assert '"equity": 9900' in latest["payload"]


def test_daily_loss_lock_resets_at_next_utc_day_but_drawdown_lock_does_not():
    from datetime import datetime, timezone, timedelta
    from backend.paper import PaperBroker
    broker = PaperBroker(balance=10000)
    broker.day = datetime.now(timezone.utc).date() - timedelta(days=1)
    broker.lock_reason = "Daily loss limit reached."
    broker._check_limits()
    assert broker.lock_reason is None
    broker.day = datetime.now(timezone.utc).date() - timedelta(days=1)
    broker.lock_reason = "Maximum drawdown reached."
    broker._check_limits()
    assert broker.lock_reason == "Maximum drawdown reached."


def test_99_percent_var_requires_250_aligned_observations():
    from backend.risk_engine import portfolio_risk_report
    frame = make_frame(320)
    position = {"symbol": "A", "side": "long", "quantity": 1, "entry": 100}
    result = portfolio_risk_report([position], {"A": 100}, {"A": frame}, 10000, 10000)
    assert result["observations"] >= 250
    assert result["historical_var_99"] is not None
    assert result["historical_es_99"] is not None


def test_completed_bar_timestamp_uses_last_closed_candle_end():
    from backend.main import completed_bar_as_of
    frame = make_frame(4)
    expected = frame.index[-2] + (frame.index[-1] - frame.index[-2])
    assert completed_bar_as_of(frame) == expected.to_pydatetime()


def test_execution_simulator_estimates_partial_market_fills_and_costs():
    from backend.execution_sim import simulate_execution
    frame = make_frame(180)
    result = simulate_execution(frame, "buy", 100, spread_bps=4, slippage_bps=3, fee_rate=0.001)
    assert result["status"] == "partial"
    assert result["filled_quantity"] > 0
    assert result["unfilled_quantity"] > 0
    assert result["fill_price"] > result["reference_price"]
    assert result["estimated_total_cost"] > 0
    assert result["limitations"].startswith("Not an exchange fill")


def test_execution_simulator_limit_order_requires_candle_touch():
    from backend.execution_sim import simulate_execution
    frame = make_frame(180)
    reference = float(frame.close.iloc[-2])
    touched = simulate_execution(frame, "buy", 10, "limit", reference * 0.997)
    untouched = simulate_execution(frame, "buy", 10, "limit", reference * 0.90)
    assert touched["status"] in {"filled", "partial"}
    assert touched["limit_touched"] is True
    assert untouched["status"] == "unfilled"
    assert untouched["filled_quantity"] == 0
    marketable = simulate_execution(frame, "buy", 10, "limit", reference * 1.10)
    assert marketable["status"] in {"filled", "partial"}
    assert marketable["fill_price"] <= reference + 1e-8


def test_cost_adjusted_momentum_backtest_uses_next_bar_and_reports_metrics():
    from backend.strategy_lab import backtest_momentum_candidate
    result = backtest_momentum_candidate(make_frame(240, drift=0.002), "A")
    assert result["status"] == "complete"
    assert result["net_of_estimated_costs"] is True
    assert result["trade_entries"] >= 1
    assert result["total_return"] > 0
    assert result["max_drawdown"] >= 0


def test_pairs_reversion_backtest_reports_cost_adjusted_metrics():
    from backend.strategy_lab import backtest_pairs_reversion
    result = backtest_pairs_reversion(
        make_frame(220, drift=0.0005),
        make_frame(220, drift=0.0004, phase=0.5),
        "A", "B",
    )
    assert result["status"] == "complete"
    assert result["net_of_estimated_costs"] is True
    assert result["observations"] >= 100
    assert "cointegration" in result["warning"]


def test_fred_macro_parser_returns_latest_observation_and_change():
    from backend.macro import parse_fred_csv
    result = parse_fred_csv(
        "observation_date,DFF\n2026-01-01,3.75\n2026-01-02,3.80\n",
        "DFF",
    )
    assert result["value"] == 3.8
    assert result["previous_value"] == 3.75
    assert result["change"] == 0.05
    assert result["unit"] == "%"


def test_fundamentals_normalizer_reports_available_fields_and_missing_values():
    from backend.fundamentals import normalize_fundamentals
    result = normalize_fundamentals("AAPL", {
        "longName": "Apple Inc.", "sector": "Technology", "currency": "USD",
        "marketCap": 1000, "trailingPE": 25.0, "profitMargins": 0.2,
    })
    assert result["status"] == "partial"
    assert result["company"] == "Apple Inc."
    assert result["metrics"]["market_cap"] == 1000
    assert result["metrics"]["forward_pe"] is None
