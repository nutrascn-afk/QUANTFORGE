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
            "sentiment_analysis","position_supervisor"} <= names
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


def test_twenty_role_pipeline_reports_data_limitations_honestly():
    import numpy as np
    import pandas as pd
    idx=pd.date_range("2025-01-01",periods=240,freq="h",tz="UTC")
    close=pd.Series(np.linspace(100,145,240)+np.sin(np.arange(240)/5),index=idx)
    frame=pd.DataFrame({"open":close-.2,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
    result=AgentPipeline().run(frame,"BTC/USD",market_frames={"BTC/USD":frame,"ETH/USD":frame},
        news_items=[],trade_history=[],timeframe="1h")
    names=[stage["agent"] for stage in result["pipeline"]]
    assert len(names)==21
    assert "order_flow" in names
    assert "predictive_model" in names
    order_flow=next(stage for stage in result["pipeline"] if stage["agent"]=="order_flow")
    assert order_flow["status"]=="unavailable"
    assert result["risk_multiplier"]<=1.0
    assert "historical_scenarios" in result["specialists"]



def _synthetic_agent_frame(periods=240):
    import numpy as np
    import pandas as pd

    idx = pd.date_range("2025-01-01", periods=periods, freq="h", tz="UTC")
    close = pd.Series(
        np.linspace(100, 145, periods) + np.sin(np.arange(periods) / 5),
        index=idx,
    )
    return pd.DataFrame(
        {
            "open": close - 0.2,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 1000,
        },
        index=idx,
    )


def test_pipeline_emits_every_core_role_once_plus_advisory_slot():
    frame = _synthetic_agent_frame()
    result = AgentPipeline().run(
        frame,
        "BTC/USD",
        market_frames={"BTC/USD": frame, "ETH/USD": frame},
        news_items=[],
        trade_history=[],
        timeframe="1h",
    )
    names = [stage["agent"] for stage in result["pipeline"]]
    expected = {
        "market_validation",
        "strategy_ensemble",
        "risk_review",
        "market_regime",
        "anomaly_detection",
        "correlation_analysis",
        "news_analysis",
        "sentiment_analysis",
        "position_supervisor",
        "liquidity",
        "volatility_forecast",
        "order_flow",
        "macro_economics",
        "multi_timeframe",
        "predictive_model",
        "pattern_recognition",
        "portfolio_allocation",
        "execution_quality",
        "trade_review",
        "black_swan",
        "ai_decision_support",
    }
    assert len(names) == 21
    assert len(names) == len(set(names))
    assert set(names) == expected
    by_name = {stage["agent"]: stage for stage in result["pipeline"]}
    assert by_name["liquidity"]["status"] == "proxy_only"
    assert by_name["execution_quality"]["status"] == "estimated"
    assert by_name["trade_review"]["status"] == "insufficient_data"
    assert by_name["order_flow"]["status"] == "unavailable"


def test_critical_specialist_exception_is_isolated_and_fails_closed(monkeypatch):
    import backend.agents as agents

    frame = _synthetic_agent_frame()
    def fail_regime(_frame):
        raise RuntimeError("injected regime failure")

    monkeypatch.setattr(agents, "market_regime", fail_regime)
    result = AgentPipeline().run(
        frame,
        "BTC/USD",
        market_frames={"BTC/USD": frame, "ETH/USD": frame},
        news_items=[],
        trade_history=[],
        timeframe="1h",
    )

    assert "market_regime" in result["agent_errors"]
    assert result["specialist_gate"]["allowed"] is False
    assert result["risk_multiplier"] == 0
    names = {stage["agent"] for stage in result["pipeline"]}
    assert "black_swan" in names
    assert "trade_review" in names


def test_order_book_depth_drives_liquidity_and_execution_quality():
    frame = _synthetic_agent_frame()
    book = {
        "bids": [[100.0, 3.0], [99.9, 4.0], [99.8, 5.0]],
        "asks": [[100.1, 2.0], [100.2, 4.0], [100.3, 5.0]],
    }
    result = AgentPipeline().run(
        frame, "BTC/USD", market_frames={"BTC/USD": frame},
        news_items=[], order_book=book, trade_history=[],
    )
    by_name = {stage["agent"]: stage for stage in result["pipeline"]}
    liquidity = by_name["liquidity"]["result"]
    execution = by_name["execution_quality"]["result"]
    assert by_name["liquidity"]["status"] == "complete"
    assert by_name["execution_quality"]["status"] == "complete"
    assert liquidity["spread_bps"] > 0
    assert liquidity["bid_depth_50bps_quote"] > 0
    assert liquidity["ask_depth_50bps_quote"] > 0
    assert execution["spread_source"] == "observed_public_order_book"
    assert execution["slippage_source"] == "configured_paper_model_assumption"
    assert by_name["order_flow"]["status"] == "complete"


def test_invalid_order_book_blocks_new_entries():
    frame = _synthetic_agent_frame()
    crossed_book = {
        "bids": [[100.2, 3.0], [100.1, 4.0]],
        "asks": [[100.1, 2.0], [100.3, 5.0]],
    }
    result = AgentPipeline().run(
        frame, "BTC/USD", market_frames={"BTC/USD": frame},
        news_items=[], order_book=crossed_book,
    )
    by_name = {stage["agent"]: stage for stage in result["pipeline"]}
    assert by_name["liquidity"]["status"] == "invalid_data"
    assert by_name["execution_quality"]["status"] == "invalid_data"
    assert by_name["order_flow"]["status"] == "invalid_data"
    assert result["specialist_gate"]["allowed"] is False
    assert result["risk_multiplier"] == 0


def test_execution_quality_audits_closed_paper_trade_fees():
    from backend.quant_research import execution_quality
    trades = [
        {"quantity": 2, "entry": 100.1, "exit": 101.2, "fees": 0.402},
        {"quantity": 1, "entry": 50.1, "exit": 49.8, "fees": 0.1998},
    ]
    result = execution_quality(0.001, 2, 3, trade_history=trades)
    assert result["status"] == "estimated"
    assert result["paper_closed_trade_observations"] == 2
    assert result["median_observed_paper_fee_bps"] is not None
    assert result["spread_source"] == "configured_assumption"
