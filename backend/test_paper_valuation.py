from backend.paper import PaperBroker, Position


def _broker_with_positions():
    broker = PaperBroker(
        balance=10_000,
        fee_rate=0.001,
        spread_bps=2,
        slippage_bps=3,
        risk_fraction=0.005,
        max_exposure=0.25,
        max_daily_loss=0.03,
        max_drawdown=0.10,
    )
    broker.cash = 7_000.0
    broker.positions = {
        "BTC/USD": Position(
            symbol="BTC/USD", side="long", quantity=0.02, entry=50_000.0,
            stop=48_000.0, target=55_000.0, margin=1_000.0,
            entry_fee=1.0, opened_at="2026-01-01T00:00:00+00:00",
            strategy="TEST",
        ),
        "ETH/USD": Position(
            symbol="ETH/USD", side="short", quantity=0.5, entry=2_000.0,
            stop=2_100.0, target=1_800.0, margin=1_000.0,
            entry_fee=1.0, opened_at="2026-01-01T00:00:00+00:00",
            strategy="TEST",
        ),
    }
    broker.marks = {"BTC/USD": 51_000.0, "ETH/USD": 1_950.0}
    return broker


def test_valuation_uses_same_equity_as_broker_state():
    broker = _broker_with_positions()
    valuation = broker.valuation()
    state = broker.state()

    assert valuation["equity"] == state["equity"]
    assert valuation["cash"] == state["cash"]
    assert valuation["open_positions"][0]["mark_price"] == 51_000.0
    assert valuation["open_positions"][1]["mark_price"] == 1_950.0
    assert valuation["open_positions"][0]["unrealized_pnl"] == 18.47
    assert valuation["open_positions"][1]["unrealized_pnl"] == 23.54
    assert valuation["unrealized_pnl"] == 42.01
    assert {p["symbol"] for p in valuation["open_positions"]} == {
        "BTC/USD", "ETH/USD"
    }


def test_valuation_does_not_change_marks_or_positions():
    broker = _broker_with_positions()
    original_marks = dict(broker.marks)
    original_positions = dict(broker.positions)

    broker.valuation()

    assert broker.marks == original_marks
    assert broker.positions == original_positions


def test_valuation_is_repeatable_for_same_snapshot():
    broker = _broker_with_positions()

    first = broker.valuation()
    second = broker.valuation()

    assert first["equity"] == second["equity"]
    assert first["unrealized_pnl"] == second["unrealized_pnl"]
    assert first["open_positions"] == second["open_positions"]
