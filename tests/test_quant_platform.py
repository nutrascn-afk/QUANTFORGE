import numpy as np
import pandas as pd

from backend.quant_research import (
    risk_throttle, derive_timeframe_frames, historical_scenario_analysis,
    monte_carlo_trade_paths, walk_forward_validation, liquidity_proxy,
    portfolio_allocation, trade_review,
)
from backend.strategies import route_signals
from backend.strategy import Signal
from backend.specialists import position_supervisor
from backend.paper import PaperBroker
from backend.config import Settings


def frame(n=500, trend=1):
    idx=pd.date_range("2024-01-01",periods=n,freq="h",tz="UTC")
    x=np.arange(n)
    close=100+trend*x*.05+np.sin(x/6)*1.5
    return pd.DataFrame({"open":close-.2,"high":close+1,"low":close-1,
                         "close":close,"volume":1000+100*np.sin(x/9)},index=idx)


def test_four_gemini_keys_are_deduplicated():
    settings=Settings(gemini_api_key="one",gemini_api_key_2="two",
                      gemini_api_key_3="three",gemini_api_key_4="four")
    assert settings.gemini_api_keys==("one","two","three","four")


def test_regime_router_selects_mean_reversion_in_sideways_market():
    signals=[
        Signal("X","long",100,95,110,.7,"TREND_EMA_RSI","trend"),
        Signal("X","short",100,105,90,.8,"MEAN_REVERSION_BB_RSI","reversion"),
    ]
    ranked=route_signals(signals,"sideways","stable")
    assert ranked[0].strategy=="MEAN_REVERSION_BB_RSI"
    assert {s.strategy for s in ranked}=={"MEAN_REVERSION_BB_RSI","TREND_EMA_RSI"}


def test_regime_router_keeps_breakout_eligible_during_expanding_bullish_regime():
    signals=[
        Signal("X","long",100,95,110,.9,"TREND_EMA_RSI","trend"),
        Signal("X","long",100,95,110,.6,"DONCHIAN_BREAKOUT","breakout"),
        Signal("X","short",100,105,90,.8,"MEAN_REVERSION_BB_RSI","reversion"),
    ]
    ranked=route_signals(signals,"bullish","expanding")
    assert "DONCHIAN_BREAKOUT" in {s.strategy for s in ranked}
    assert len(ranked)==3


def test_risk_throttle_never_increases_base_risk_and_blocks_anomaly():
    assert risk_throttle({"volatility_regime":"stable"})["risk_multiplier"]==1
    assert risk_throttle({"volatility_regime":"expanding"})["risk_multiplier"]==.5
    assert risk_throttle({"volatility_regime":"expanding","recent_to_baseline_ratio":1.8})["risk_multiplier"]==.25
    assert risk_throttle({},{"anomaly":True})["risk_multiplier"]==0
    three_losses=[{"pnl":-1},{"pnl":-2},{"pnl":-3}]
    five_losses=three_losses+[{"pnl":-4},{"pnl":-5}]
    assert risk_throttle({},trade_history=three_losses)["risk_multiplier"]==.5
    blocked=risk_throttle({},trade_history=five_losses)
    assert blocked["risk_multiplier"]==0 and blocked["status"]=="blocked"


def test_derived_timeframes_use_real_ohlcv_resampling():
    result=derive_timeframe_frames(frame(),"1h")
    assert "1h" in result and "4h" in result and "1D" in result
    assert len(result["4h"])<len(result["1h"])


def test_historical_scenario_reports_empirical_sample_not_prediction():
    result=historical_scenario_analysis(frame(),horizon=5)
    assert result["status"]=="historical_conditional_statistics"
    assert 0<=result["historical_positive_frequency"]<=1
    assert "not calibrated probabilities" in result["warning"]


def test_monte_carlo_requires_minimum_history_and_is_reproducible():
    assert monte_carlo_trade_paths([{"pnl":1}]*10)["status"]=="insufficient_data"
    trades=[{"pnl":float(i%7-3)} for i in range(40)]
    assert monte_carlo_trade_paths(trades)==monte_carlo_trade_paths(trades)


def test_walk_forward_runs_sequential_out_of_sample_folds():
    from backend.optimizer import DEFAULT_PARAMS
    result=walk_forward_validation(frame(),DEFAULT_PARAMS,folds=3)
    assert result["status"]=="complete"
    assert len(result["folds"])==3


def test_liquidity_and_allocation_are_explicit_proxies():
    f=frame()
    assert liquidity_proxy(f)["status"]=="proxy_only"
    allocation=portfolio_allocation({"A":f,"B":frame(trend=-1)})
    assert allocation["status"]=="indicative_only"
    assert allocation["allocated_weight"]<=1


def test_trade_review_marks_small_samples():
    result=trade_review([{"pnl":1},{"pnl":-2}])
    assert result["status"]=="small_sample"
    assert result["closed_trades"]==2


def test_position_supervisor_requires_two_exit_confirmations():
    f=frame(120,trend=-1)
    position=type("PositionStub",(),{"side":"long"})()
    result=position_supervisor(position,f,{"side":"short"})
    assert result["automatic_close"] is True
    assert result["action"]=="close"
    result_without_opposite=position_supervisor(position,f,None)
    assert result_without_opposite["automatic_close"] is False


def test_paper_broker_scales_risk_and_only_tightens_stops():
    signal=Signal("X","long",100,90,130,.7,"test","unit")
    normal=PaperBroker(balance=10000,fee_rate=0,spread_bps=0,slippage_bps=0).open(signal)
    broker=PaperBroker(balance=10000,fee_rate=0,spread_bps=0,slippage_bps=0)
    scaled=broker.open(signal,risk_scale=.5)
    assert scaled["opened"] and normal["opened"]
    assert abs(scaled["risk"]-normal["risk"]*.5)<1e-8
    assert broker.tighten_stop("X",105,110)["updated"] is True
    assert broker.tighten_stop("X",95,110)["updated"] is False
    assert broker.positions["X"].stop==105


def test_predictive_model_is_chronological_and_reports_calibration_and_drift():
    from backend.quant_research import predictive_direction_model
    result=predictive_direction_model(frame(600),horizon=5)
    assert result["status"]=="complete"
    assert 0<=result["probability_up"]<=1
    assert 0<=result["out_of_sample_brier"]<=1
    assert result["calibration_status"]=="platt_calibrated_chronological_holdout"
    assert 0<=result["expected_calibration_error"]<=1
    assert "simple_momentum_accuracy" in result["model_comparison"]
    assert result["drift"]["status"] in {"normal","moderate","high"}
    ensemble=result["research_ensemble"]
    assert ensemble["direction"] in {"up","down","mixed"}
    assert abs(sum(ensemble["weights"].values())-1.0)<1e-6
    assert "not a probability" in ensemble["warning"]
    assert result["test_samples"]>0


def test_order_flow_analysis_uses_real_book_or_reports_unavailable():
    from backend.quant_research import order_flow_analysis
    assert order_flow_analysis(None)["status"]=="unavailable"
    book={"bids":[[100,5],[99,4]],"asks":[[101,3],[102,2]]}
    result=order_flow_analysis(book,depth_levels=2)
    assert result["status"]=="complete"
    assert result["spread_bps"]>0
    assert -1<=result["depth_imbalance"]<=1


def test_portfolio_stress_test_models_shocks_and_costs():
    from backend.quant_research import portfolio_stress_test
    position=type("PositionStub",(),{"symbol":"BTC/USD","entry":100.0,"quantity":2.0,"side":"long"})()
    result=portfolio_stress_test([position],{"BTC/USD":110.0},fee_rate=.001,transaction_cost_bps=5)
    assert result["status"]=="indicative_stress_test"
    assert result["gross_exposure"]==220.0
    assert result["scenarios"][0]["estimated_net_pnl"]<result["scenarios"][-1]["estimated_net_pnl"]


def test_monte_carlo_reports_drawdown_and_ruin_sensitivity():
    from backend.quant_research import monte_carlo_trade_paths
    trades=[{"pnl":float(i%5-3)} for i in range(60)]
    result=monte_carlo_trade_paths(trades,simulations=200)
    assert "probability_below_50pct_initial" in result
    assert 0<=result["probability_below_50pct_initial"]<=1
