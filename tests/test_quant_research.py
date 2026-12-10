import numpy as np
import pandas as pd
from backend.quant_research import (volatility_forecast,liquidity_proxy,execution_quality,
    black_swan_risk,portfolio_allocation,trade_review,multi_timeframe_analysis)
from backend.agents import route_strategy_signals
from backend.strategy import Signal

def make_frame(values):
    idx=pd.date_range("2025-01-01",periods=len(values),freq="h",tz="UTC")
    close=pd.Series(values,index=idx,dtype=float)
    return pd.DataFrame({"open":close,"high":close+1,"low":close-1,"close":close,"volume":1000.0},index=idx)

def test_volatility_forecast_and_liquidity_proxy_are_labeled():
    f=make_frame(np.linspace(100,130,120))
    assert volatility_forecast(f)["status"]=="complete"
    result=liquidity_proxy(f)
    assert result["status"]=="proxy_only"
    assert "order-book" in result["method"]

def test_execution_quality_uses_configured_round_trip_costs():
    assert execution_quality(.001,2,3)["estimated_round_trip_cost_bps"]==30

def test_black_swan_heuristic_escalates_combined_signals():
    assert black_swan_risk({"anomaly":True},{"risk_headlines":[{}]})["level"]=="elevated"
    assert black_swan_risk({"anomaly":False},{"risk_headlines":[]})["level"]=="normal"

def test_portfolio_allocation_caps_weights():
    f=make_frame(np.linspace(100,150,120))
    result=portfolio_allocation({"A":f,"B":f})
    assert result["status"]=="indicative_only"
    assert all(v<=.25 for v in result["weights"].values())

def test_trade_review_reports_small_sample_and_expectancy():
    result=trade_review([{"pnl":10},{"pnl":-5},{"pnl":15}])
    assert result["status"]=="small_sample"
    assert result["expectancy"]>0

def test_multi_timeframe_analysis_requires_data_and_reports_alignment():
    f=make_frame(np.linspace(100,150,120))
    result=multi_timeframe_analysis({"1h":f,"4h":f.iloc[:20]})
    assert result["status"]=="complete"
    assert result["timeframes"]["4h"]["status"]=="insufficient_data"

def test_strategy_router_abstains_when_no_signal_matches_regime():
    signal=Signal("BTC/USD","short",100,110,80,.8,"DONCHIAN_BREAKOUT","test")
    selected,route=route_strategy_signals([signal],{"regime":"bullish"})
    assert selected is None
    assert route["mode"]=="trend_following"


def test_volatility_risk_multiplier_only_reduces_base_risk():
    assert volatility_risk_multiplier({"status":"complete","volatility_regime":"expanding","atr_pct":1})==.5
    assert volatility_risk_multiplier({"status":"complete","volatility_regime":"stable","atr_pct":4})==.75
    assert volatility_risk_multiplier({"status":"complete","volatility_regime":"stable","atr_pct":1})==1.0
    assert volatility_risk_multiplier({"status":"insufficient_data"})==.5
