import pytest

from backend import agents


def _install_pipeline_stubs(monkeypatch, failing_agent=None):
    def fail(*args, **kwargs):
        raise RuntimeError("simulated specialist failure")

    monkeypatch.setattr(agents, "market_regime", lambda frame: {"status":"complete","regime":"trend"})
    monkeypatch.setattr(agents, "anomaly_detection",
        fail if failing_agent=="anomaly_detection" else
        lambda frame: {"status":"complete","anomaly":False,"detail":"normal"})
    monkeypatch.setattr(agents, "volatility_forecast",
        fail if failing_agent=="volatility_forecast" else
        lambda frame: {"status":"complete","volatility_regime":"normal"})
    monkeypatch.setattr(agents, "news_analysis",
        fail if failing_agent=="news_analysis" else
        lambda items: {"status":"complete","headline_count":0,"risk_headlines":[]})
    monkeypatch.setattr(agents, "sentiment_analysis", lambda items: {"status":"complete","label":"neutral"})
    monkeypatch.setattr(agents, "correlation_analysis",
        lambda frames: {"status":"complete","pairs":[],"high_correlation_pairs":[]})
    monkeypatch.setattr(agents, "derive_timeframe_frames", lambda frame,timeframe: {})
    monkeypatch.setattr(agents, "multi_timeframe_analysis",
        lambda frames: {"status":"complete","alignment":"aligned"})
    monkeypatch.setattr(agents, "historical_scenario_analysis", lambda frame: {"status":"complete","scenarios":[]})
    monkeypatch.setattr(agents, "generate_all_signals", lambda frame,symbol: [])
    monkeypatch.setattr(agents, "route_signals", lambda signals,regime,volatility: [])
    monkeypatch.setattr(agents, "liquidity_proxy", lambda frame, order_book=None: {"status":"complete","method":"ohlcv_proxy"})
    monkeypatch.setattr(agents, "order_flow_analysis", lambda book: {"status":"indicative_only","note":"No order book"})
    monkeypatch.setattr(agents, "predictive_direction_model",
        lambda frame: {"status":"complete","model_direction":"neutral"})
    monkeypatch.setattr(agents, "pattern_recognition", lambda frame: {"status":"complete","patterns":[]})
    monkeypatch.setattr(agents, "portfolio_allocation",
        fail if failing_agent=="portfolio_allocation" else
        lambda frames: {"status":"complete","weights":{}})
    monkeypatch.setattr(agents, "dynamic_risk_budget",
        lambda frames,symbol,positions: {"status":"complete","risk_scale":1.0,"method":"test"})
    monkeypatch.setattr(agents, "execution_quality",
        fail if failing_agent=="execution_quality" else
        lambda fee,spread,slippage,order_book=None,trade_history=None: {"status":"complete","estimated_round_trip_cost_bps":10})
    monkeypatch.setattr(agents, "trade_review", lambda trades: {"status":"complete","closed_trades":len(trades)})
    monkeypatch.setattr(agents, "black_swan_risk",
        lambda anomaly,news: {"status":"complete","level":"normal"})
    monkeypatch.setattr(agents, "risk_throttle",
        lambda volatility,anomaly,black_swan,trades: {"status":"complete","risk_multiplier":1.0,"reason":"normal"})


@pytest.mark.parametrize("failing_agent", [
    "anomaly_detection", "news_analysis", "volatility_forecast",
    "portfolio_allocation", "execution_quality",
])
def test_one_specialist_failure_does_not_abort_remaining_agents(monkeypatch, failing_agent):
    _install_pipeline_stubs(monkeypatch, failing_agent)
    result = agents.AgentPipeline().run(
        frame=list(range(100)),
        symbol="BTC/USD",
        market_frames={"BTC/USD": []},
        news_items=[],
        open_positions={},
        trade_history=[],
        timeframe="1h",
        macro_context={"status":"complete","indicators":[]},
    )

    statuses = {stage["agent"]: stage["status"] for stage in result["pipeline"]}
    expected = {
        "market_validation", "strategy_ensemble", "risk_review", "market_regime",
        "anomaly_detection", "correlation_analysis", "news_analysis", "sentiment_analysis",
        "position_supervisor", "liquidity", "volatility_forecast", "order_flow",
        "macro_economics", "multi_timeframe", "predictive_model", "pattern_recognition",
        "portfolio_allocation", "execution_quality", "trade_review", "black_swan",
        "ai_decision_support",
    }
    assert expected.issubset(statuses)
    assert statuses[failing_agent] == "error"
    assert statuses["trade_review"] == "complete"
    assert statuses["black_swan"] == "complete"
    assert "error" not in result
    assert result["agent_errors"]
    assert result["specialist_gate"]["allowed"] is False
    assert result["risk_multiplier"] == 0.0


def test_position_supervisor_failure_never_closes_position(monkeypatch):
    _install_pipeline_stubs(monkeypatch)
    monkeypatch.setattr(agents, "position_supervisor",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("supervisor failed")))
    result = agents.AgentPipeline().run(
        frame=list(range(100)), symbol="BTC/USD", position={"quantity":1},
        market_frames={"BTC/USD":[]}, open_positions={}, trade_history=[],
        macro_context={"status":"complete","indicators":[]})
    stage = next(item for item in result["pipeline"] if item["agent"]=="position_supervisor")
    assert stage["status"] == "error"
    assert result["specialists"]["position_supervisor"]["action"] == "hold"
    assert result["specialists"]["position_supervisor"]["automatic_close"] is False
    assert result["specialist_gate"]["allowed"] is True
