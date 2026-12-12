import pytest

from backend.learning import analyse_closed_trades, shadow_champion_decision


def trade(pnl, strategy="EMA", symbol="BTC/USD", market="crypto"):
    return {"pnl": pnl, "strategy": strategy, "symbol": symbol, "market": market}


def test_learning_groups_winners_and_losers_by_market_and_asset():
    rows = [trade(2) for _ in range(6)] + [trade(-1, strategy="RSI") for _ in range(6)]
    report = analyse_closed_trades(rows, minimum_group=5, window=3)
    assert report["status"] == "complete"
    assert report["closed_trades"] == 12
    assert report["winners"][0]["strategy"] == "EMA"
    assert report["losers"][0]["strategy"] == "RSI"


def test_learning_flags_material_strategy_degradation_with_minimum_windows():
    rows = [trade(2) for _ in range(10)] + [trade(-1) for _ in range(10)]
    report = analyse_closed_trades(rows, minimum_group=5, window=10)
    assert report["degraded_count"] == 1
    assert report["strategy_degradation"][0]["status"] == "degraded"


def test_learning_does_not_infer_degradation_from_small_sample():
    report = analyse_closed_trades([trade(-2) for _ in range(9)], minimum_group=5, window=10)
    assert report["degraded_count"] == 0
    assert report["patterns"][0]["trades"] == 9


def test_learning_ignores_non_finite_pnl():
    report = analyse_closed_trades([trade(float("nan")), trade(1)])
    assert report["closed_trades"] == 1


def test_shadow_candidate_needs_eligibility_and_oos_sample():
    assert shadow_champion_decision(None, {"status": "candidate_only"})["action"] == "reject"
    assert shadow_champion_decision(None, {
        "status": "eligible_for_human_review",
        "walk_forward": {"oos_trades": 5, "average_return_pct": 2, "average_max_drawdown": .1},
    })["action"] == "reject"


def test_shadow_automatically_rolls_back_research_champion_if_validation_worsens():
    current = {
        "validation": {"average_return_pct": 2.0, "average_max_drawdown": .08, "markets_tested": 6, "markets_required": 6, "oos_trades": 150},
        "previous": {"params": {"fast_period": 10}, "validation": {"average_return_pct": 1.5, "average_max_drawdown": .07}},
    }
    candidate = {
        "status": "eligible_for_human_review",
        "walk_forward": {"markets_tested": 6, "markets_required": 6, "oos_trades": 150, "average_return_pct": .5, "average_max_drawdown": .12},
    }
    result = shadow_champion_decision(current, candidate)
    assert result["action"] == "rollback_shadow"
    assert result["restored"]["params"]["fast_period"] == 10


def test_shadow_never_promotes_to_production():
    candidate = {
        "status": "eligible_for_human_review",
        "walk_forward": {"markets_tested": 6, "markets_required": 6, "oos_trades": 150, "average_return_pct": 2, "average_max_drawdown": .05},
    }
    assert shadow_champion_decision(None, candidate)["action"] == "retain_shadow"


def test_shadow_does_not_rollback_on_incomplete_market_data():
    current = {
        "validation": {"average_return_pct": 2.0, "average_max_drawdown": .08},
        "previous": {"params": {"fast_period": 10}},
    }
    candidate = {
        "status": "insufficient_market_coverage",
        "walk_forward": {"markets_tested": 3, "markets_required": 6, "oos_trades": 50},
    }
    result = shadow_champion_decision(current, candidate)
    assert result["action"] == "retain_shadow"
