from scripts.run_strategy_research import STRATEGY_FILTERS, training_score


def test_research_matrix_covers_bot_strategy_families():
    assert set(STRATEGY_FILTERS) == {
        "all", "trend", "breakout", "mean_reversion", "momentum"
    }
    assert STRATEGY_FILTERS["all"] is None
    assert len({tuple(v or []) for v in STRATEGY_FILTERS.values()}) == 5


def test_training_selection_requires_minimum_trades_and_finite_profit_factor():
    assert training_score({
        "trades": 9, "profit_factor": 2.0,
        "return_pct": 12.0, "max_drawdown": 0.05,
    }) is None
    assert training_score({
        "trades": 10, "profit_factor": None,
        "return_pct": 12.0, "max_drawdown": 0.05,
    }) is None


def test_training_objective_is_return_minus_drawdown_penalty():
    metrics = {
        "trades": 15, "profit_factor": 1.4,
        "return_pct": 8.0, "max_drawdown": 0.06,
    }
    assert training_score(metrics) == 2.0
