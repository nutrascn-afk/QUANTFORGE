from backend.optimizer import _assess_oos_consistency


def _symbol_result(symbol, *, trades=10, positive_folds=2, expectancy=1.0,
                   candidate_return=2.0, baseline_return=1.0,
                   candidate_drawdown=0.02, baseline_drawdown=0.02):
    return {
        "symbol": symbol,
        "walk_forward": {
            "oos_trades": trades,
            "positive_folds": positive_folds,
            "folds": [{}, {}, {}],
            "expectancy": expectancy,
            "average_return_pct": candidate_return,
            "baseline_average_return_pct": baseline_return,
            "average_max_drawdown": candidate_drawdown,
            "baseline_average_max_drawdown": baseline_drawdown,
        },
    }


def test_oos_gate_requires_consistent_evidence_on_every_symbol():
    results = [_symbol_result("BTC/USD"), _symbol_result("ETH/USD")]
    report = _assess_oos_consistency(results, ["BTC/USD", "ETH/USD"], 20)

    assert report["eligible_for_human_review"] is True
    assert report["coverage_complete"] is True
    assert all(item["eligible"] for item in report["per_symbol_checks"])


def test_oos_gate_rejects_trade_count_concentrated_in_one_symbol():
    results = [
        _symbol_result("BTC/USD", trades=18),
        _symbol_result("ETH/USD", trades=2),
    ]
    report = _assess_oos_consistency(results, ["BTC/USD", "ETH/USD"], 20)

    assert report["eligible_for_human_review"] is False
    assert "insufficient_symbol_oos_trades" in report["per_symbol_checks"][1]["reasons"]


def test_oos_gate_rejects_inconsistent_or_negative_symbol_results():
    results = [
        _symbol_result("BTC/USD", positive_folds=1),
        _symbol_result("ETH/USD", expectancy=-0.1),
    ]
    report = _assess_oos_consistency(results, ["BTC/USD", "ETH/USD"], 20)

    assert report["eligible_for_human_review"] is False
    assert "insufficient_positive_fold_consistency" in report["per_symbol_checks"][0]["reasons"]
    assert "non_positive_net_expectancy" in report["per_symbol_checks"][1]["reasons"]


def test_oos_gate_rejects_excessive_drawdown_degradation():
    results = [
        _symbol_result("BTC/USD", candidate_drawdown=0.03, baseline_drawdown=0.02),
        _symbol_result("ETH/USD"),
    ]
    report = _assess_oos_consistency(results, ["BTC/USD", "ETH/USD"], 20)

    assert report["eligible_for_human_review"] is False
    assert "drawdown_degradation_exceeds_0_5pp" in report["per_symbol_checks"][0]["reasons"]


def test_oos_gate_rejects_missing_symbol_validation():
    results = [_symbol_result("BTC/USD")]
    report = _assess_oos_consistency(results, ["BTC/USD", "ETH/USD"], 20)

    assert report["eligible_for_human_review"] is False
    assert report["coverage_complete"] is False
