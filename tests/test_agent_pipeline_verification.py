import pandas as pd

import backend.agents as agents


CORE_AGENT_IDS = {
    "market_validation", "strategy_ensemble", "risk_review", "market_regime",
    "anomaly_detection", "correlation_analysis", "news_analysis",
    "sentiment_analysis", "position_supervisor", "liquidity",
    "volatility_forecast", "order_flow", "macro_economics",
    "multi_timeframe", "predictive_model", "pattern_recognition",
    "portfolio_allocation", "execution_quality", "trade_review", "black_swan",
}


def _ohlcv_frame():
    index = pd.date_range("2026-01-01", periods=240, freq="h", tz="UTC")
    close = pd.Series([100 + i * 0.05 + (i % 7) * 0.02 for i in range(len(index))], index=index)
    return pd.DataFrame({
        "open": close - 0.02,
        "high": close + 0.2,
        "low": close - 0.2,
        "close": close,
        "volume": 1000.0,
    }, index=index)


def test_all_twenty_core_agents_execute_and_report_a_stage(monkeypatch):
    monkeypatch.setattr(agents, "market_regime", lambda frame: {"status": "complete", "regime": "trend", "confidence": 0.8})
    monkeypatch.setattr(agents, "anomaly_detection", lambda frame: {"status": "complete", "anomaly": False, "detail": "normal"})
    monkeypatch.setattr(agents, "volatility_forecast", lambda frame: {"status": "complete", "volatility_regime": "normal", "atr": 0.2})
    monkeypatch.setattr(agents, "news_analysis", lambda items: {"status": "complete", "headline_count": 0, "risk_headlines": []})
    monkeypatch.setattr(agents, "sentiment_analysis", lambda items: {"status": "complete", "label": "neutral"})
    monkeypatch.setattr(agents, "correlation_analysis", lambda frames: {"status": "complete", "pairs": [], "high_correlation_pairs": []})
    monkeypatch.setattr(agents, "multi_timeframe_analysis", lambda frames: {"status": "complete", "alignment": "aligned"})
    monkeypatch.setattr(agents, "derive_timeframe_frames", lambda frame, timeframe: {})
    monkeypatch.setattr(agents, "historical_scenario_analysis", lambda frame: {"status": "complete", "scenarios": []})
    monkeypatch.setattr(agents, "generate_all_signals", lambda frame, symbol: [])
    monkeypatch.setattr(agents, "route_signals", lambda signals, regime, volatility: [])
    monkeypatch.setattr(agents, "rank_strategy_candidates", lambda *args: ([], {"status": "complete", "ranked_candidates": []}))
    monkeypatch.setattr(agents, "position_supervisor", lambda *args: {"status": "complete", "action": "hold", "reason": "reviewed"})
    monkeypatch.setattr(agents, "liquidity_proxy", lambda frame, order_book=None: {"status": "proxy_only", "method": "ohlcv_proxy"})
    monkeypatch.setattr(agents, "order_flow_analysis", lambda book: {"status": "unavailable", "note": "No order book supplied"})
    monkeypatch.setattr(agents, "predictive_direction_model", lambda frame: {"status": "complete", "model_direction": "neutral"})
    monkeypatch.setattr(agents, "pattern_recognition", lambda frame: {"status": "complete", "patterns": []})
    monkeypatch.setattr(agents, "portfolio_allocation", lambda frames: {"status": "complete", "weights": {}})
    monkeypatch.setattr(agents, "dynamic_risk_budget", lambda *args: {"status": "complete", "risk_scale": 1.0, "method": "test"})
    monkeypatch.setattr(agents, "execution_quality", lambda *args: {"status": "estimated", "estimated_round_trip_cost_bps": 10})
    monkeypatch.setattr(agents, "trade_review", lambda trades: {"status": "small_sample", "closed_trades": len(trades)})
    monkeypatch.setattr(agents, "black_swan_risk", lambda *args: {"status": "complete", "level": "low"})
    monkeypatch.setattr(agents, "risk_throttle", lambda *args: {"risk_multiplier": 1.0, "reason": "normal"})

    result = agents.AgentPipeline().run(
        _ohlcv_frame(), "BTC/USD", market_frames={"BTC/USD": _ohlcv_frame()},
        news_items=[], position=object(), open_positions={}, trade_history=[], timeframe="1h",
        order_book=None, macro_context={"status": "complete", "indicators": []},
    )

    observed = {stage["agent"] for stage in result["pipeline"]}
    assert CORE_AGENT_IDS <= observed
    assert len(CORE_AGENT_IDS) == 20
    assert result["agent_errors"] == {}
    assert result["specialist_gate"]["allowed"] is True
    assert next(stage for stage in result["pipeline"] if stage["agent"] == "ai_decision_support")["status"] == "configured_on_demand"


def test_critical_agent_failure_is_isolated_and_fails_closed(monkeypatch):
    monkeypatch.setattr(agents, "market_regime", lambda frame: (_ for _ in ()).throw(RuntimeError("synthetic failure")))
    monkeypatch.setattr(agents, "anomaly_detection", lambda frame: {"status": "complete", "anomaly": False})
    monkeypatch.setattr(agents, "volatility_forecast", lambda frame: {"status": "complete", "volatility_regime": "normal"})
    monkeypatch.setattr(agents, "news_analysis", lambda items: {"status": "complete", "headline_count": 0, "risk_headlines": []})
    monkeypatch.setattr(agents, "sentiment_analysis", lambda items: {"status": "complete", "label": "neutral"})
    monkeypatch.setattr(agents, "correlation_analysis", lambda frames: {"status": "complete", "pairs": [], "high_correlation_pairs": []})
    monkeypatch.setattr(agents, "multi_timeframe_analysis", lambda frames: {"status": "complete", "alignment": "aligned"})
    monkeypatch.setattr(agents, "derive_timeframe_frames", lambda frame, timeframe: {})
    monkeypatch.setattr(agents, "historical_scenario_analysis", lambda frame: {"status": "complete", "scenarios": []})
    monkeypatch.setattr(agents, "generate_all_signals", lambda frame, symbol: [])
    monkeypatch.setattr(agents, "route_signals", lambda signals, regime, volatility: [])
    monkeypatch.setattr(agents, "rank_strategy_candidates", lambda *args: ([], {"status": "complete", "ranked_candidates": []}))
    monkeypatch.setattr(agents, "liquidity_proxy", lambda frame: {"status": "proxy_only", "method": "ohlcv_proxy"})
    monkeypatch.setattr(agents, "order_flow_analysis", lambda book: {"status": "unavailable", "note": "No order book"})
    monkeypatch.setattr(agents, "predictive_direction_model", lambda frame: {"status": "complete", "model_direction": "neutral"})
    monkeypatch.setattr(agents, "pattern_recognition", lambda frame: {"status": "complete", "patterns": []})
    monkeypatch.setattr(agents, "portfolio_allocation", lambda frames: {"status": "complete", "weights": {}})
    monkeypatch.setattr(agents, "dynamic_risk_budget", lambda *args: {"status": "complete", "risk_scale": 1.0, "method": "test"})
    monkeypatch.setattr(agents, "execution_quality", lambda *args: {"status": "estimated", "estimated_round_trip_cost_bps": 10})
    monkeypatch.setattr(agents, "trade_review", lambda trades: {"status": "small_sample", "closed_trades": len(trades)})
    monkeypatch.setattr(agents, "black_swan_risk", lambda *args: {"status": "complete", "level": "low"})
    monkeypatch.setattr(agents, "risk_throttle", lambda *args: {"risk_multiplier": 1.0, "reason": "normal"})

    result = agents.AgentPipeline().run(
        _ohlcv_frame(), "BTC/USD", market_frames={"BTC/USD": _ohlcv_frame()},
        news_items=[], open_positions={}, trade_history=[], timeframe="1h",
        order_book=None, macro_context={"status": "complete", "indicators": []},
    )

    assert "market_regime" in result["agent_errors"]
    assert result["specialist_gate"]["allowed"] is False
    assert result["risk_multiplier"] == 0
