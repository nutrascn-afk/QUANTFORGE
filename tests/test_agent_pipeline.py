from backend.agents import AgentPipeline

def test_pipeline_reports_all_specialists():
    import numpy as np
    import pandas as pd
    idx=pd.date_range("2025-01-01",periods=120,freq="h",tz="UTC")
    close=pd.Series(np.linspace(100,130,120),index=idx)
    frame=pd.DataFrame({"open":close,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
    result=AgentPipeline().run(frame,"BTC/USD",market_frames={"BTC/USD":frame},news_items=[])
    names={stage["agent"] for stage in result["pipeline"]}
    assert {"market_validation","strategy_ensemble","risk_review","market_regime",
            "anomaly_detection","correlation_analysis","news_analysis",
            "sentiment_analysis","position_supervisor","strategy_router","volatility_forecast",
            "liquidity_proxy","pattern_recognition","execution_quality","black_swan_risk",
            "portfolio_allocation","trade_review"} <= names
    assert result["specialists"]["position_supervisor"]["automatic_close"] is False

def test_correlated_existing_position_blocks_new_entry():
    import numpy as np
    import pandas as pd
    idx=pd.date_range("2025-01-01",periods=120,freq="h",tz="UTC")
    close=pd.Series(np.linspace(100,130,120),index=idx)
    frame=pd.DataFrame({"open":close,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
    result=AgentPipeline().run(frame,"BTC/USD",market_frames={"BTC/USD":frame,"ETH/USD":frame},
                               news_items=[],open_positions={"ETH/USD":object()})
    assert result["specialist_gate"]["allowed"] is False
    assert "ETH/USD" in result["specialist_gate"]["reasons"][0]
