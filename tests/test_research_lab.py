import numpy as np
import pandas as pd
from backend.research_lab import (monte_carlo_trade_paths,walk_forward_validation,
    train_direction_baseline,stress_test_positions,portfolio_risk_metrics)


def make_frame(n=300,seed=5):
    rng=np.random.default_rng(seed)
    returns=rng.normal(.0002,.01,n)
    close=100*np.exp(np.cumsum(returns))
    idx=pd.date_range("2025-01-01",periods=n,freq="h",tz="UTC")
    series=pd.Series(close,index=idx)
    return pd.DataFrame({"open":series,"high":series*1.01,"low":series*.99,
        "close":series,"volume":rng.integers(100,10000,n)},index=idx)


def test_monte_carlo_requires_history_and_returns_risk_percentiles():
    assert monte_carlo_trade_paths([{"pnl":1}]*5)["status"]=="insufficient_data"
    result=monte_carlo_trade_paths([{"pnl":v} for v in [10,-5,8,-2,7,-4,9,-3,5,-1]])
    assert result["status"]=="complete"
    assert "95" in result["max_drawdown_percentiles"]


def test_walk_forward_uses_chronological_test_folds():
    result=walk_forward_validation(make_frame(300))
    assert result["status"]=="complete"
    assert len(result["folds"])==3
    assert all(f["train_bars"]>=120 for f in result["folds"])


def test_direction_model_is_research_only_and_chronological():
    result=train_direction_baseline(make_frame(300))
    assert result["status"]=="research_only"
    assert result["test_samples"]>=30
    assert "accuracy" in result


def test_stress_test_shows_directional_long_short_effect():
    result=stress_test_positions([
        {"side":"long","entry":100,"quantity":2},
        {"side":"short","entry":100,"quantity":1},
    ],shocks=(-.1,.1))
    assert result["scenarios"][0]["estimated_pnl"]==-10
    assert result["scenarios"][1]["estimated_pnl"]==10


def test_portfolio_risk_aligns_series_and_reports_var():
    a=make_frame(150,1);b=make_frame(150,2)
    result=portfolio_risk_metrics({"A":a,"B":b})
    assert result["status"]=="complete"
    assert result["observations"]>=100
    assert result["historical_var_95_per_bar_pct"]<=0
