import numpy as np
import pandas as pd
from backend.strategies import generate_all_signals

def test_strategy_ensemble_returns_list_for_valid_data():
 idx=pd.date_range("2025-01-01",periods=240,freq="h",tz="UTC")
 close=100+np.linspace(0,20,240)+np.sin(np.arange(240)/4)
 frame=pd.DataFrame({"open":close-.2,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
 result=generate_all_signals(frame,"TEST")
 assert isinstance(result,list)
 assert all(s.symbol=="TEST" for s in result)


from backend.strategy import Signal
from backend.strategies import rank_strategy_candidates, route_signals


def _signal(strategy, side="long", confidence=0.7, rr=2.0):
    price=100.0
    risk=2.0
    reward=risk*rr
    return Signal("TEST",side,price,
                  price-risk if side=="long" else price+risk,
                  price+reward if side=="long" else price-reward,
                  confidence,strategy,"synthetic test candidate")


def test_sideways_regime_prioritizes_mean_reversion_over_trend():
    mean=_signal("MEAN_REVERSION_BB_RSI",confidence=0.68)
    trend=_signal("TREND_EMA_RSI",confidence=0.80,rr=2.0)
    ranked,report=rank_strategy_candidates([trend,mean],"sideways","stable",0.9)
    assert ranked[0].strategy=="MEAN_REVERSION_BB_RSI"
    assert report["ranked_candidates"][0]["selected"] is True
    assert "sideways" in report["ranked_candidates"][0]["rationale"][0]


def test_bullish_regime_penalizes_opposing_direction():
    aligned=_signal("MOMENTUM_ROC_EMA","long",0.70)
    opposing=_signal("MOMENTUM_ROC_EMA","short",0.85)
    ranked=route_signals([opposing,aligned],"bullish","stable",0.95)
    assert ranked[0] is aligned


def test_expanding_volatility_prefers_breakout_when_quality_is_comparable():
    breakout=_signal("DONCHIAN_BREAKOUT","long",0.70)
    momentum=_signal("MOMENTUM_ROC_EMA","long",0.70)
    ranked,report=rank_strategy_candidates([momentum,breakout],"bullish","expanding",0.9)
    assert ranked[0] is breakout
    assert any("breakout favored" in reason for reason in report["ranked_candidates"][0]["rationale"])


def test_invalid_stop_target_geometry_is_rejected():
    valid=_signal("TREND_EMA_RSI")
    invalid=Signal("TEST","long",100,101,110,0.99,"INVALID","stop above long entry")
    ranked,report=rank_strategy_candidates([invalid,valid],"unknown","stable",0)
    assert ranked==[valid]
    assert report["valid_candidate_count"]==1


def test_low_confidence_regime_falls_back_to_neutral_ranking():
    first=_signal("TREND_EMA_RSI","long",0.75)
    second=_signal("MEAN_REVERSION_BB_RSI","long",0.60)
    ranked,report=rank_strategy_candidates([second,first],"bullish","stable",0.1)
    assert ranked[0] is first
    assert report["regime"]=="unknown"
    assert report["regime_confidence"]==0.0


def test_router_reports_risk_reward_and_never_promotes_research_only_strategies():
    candidate=_signal("MEAN_REVERSION_BB_RSI",confidence=0.7,rr=2.5)
    _,report=rank_strategy_candidates([candidate],"sideways","contracting",0.8)
    assert report["ranked_candidates"][0]["risk_reward_ratio"]==2.5
    assert "Pairs" in report["execution_scope"]


def test_ema_trend_candidate_is_not_discarded_in_sideways_regime():
    ema_candidate = _signal("TREND_EMA_RSI", "long", confidence=0.66)
    ranked = route_signals([ema_candidate], "sideways", "stable", 0.9)
    assert ema_candidate in ranked


def test_router_does_not_discard_momentum_when_volatility_expands():
    momentum = _signal("MOMENTUM_ROC_EMA", "long", confidence=0.66)
    ranked = route_signals([momentum], "bullish", "expanding", 0.9)
    assert momentum in ranked


def test_real_ema_crossover_survives_sideways_router():
    from backend.strategies import trend_signal

    x = np.arange(40)
    close = np.concatenate([
        np.linspace(110.0, 90.0, 80),
        90.0 + 0.12 * x + 1.5 * np.sin(x * 0.7),
    ])
    index = pd.date_range("2026-01-01", periods=len(close), freq="h", tz="UTC")
    frame = pd.DataFrame({
        "open": close,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": 1000.0,
    }, index=index)

    candidate = trend_signal(frame, "TEST")
    assert candidate is not None
    assert candidate.strategy == "TREND_EMA_RSI"
    ranked = route_signals([candidate], "sideways", "stable", 0.9)
    assert candidate in ranked


def test_live_pipeline_and_backtest_engine_rank_the_same_ema_candidates():
    from backend.engine import generate_ranked_candidates, rank_candidates
    from backend.strategies import generate_all_signals

    x = np.arange(40)
    close = np.concatenate([
        np.linspace(110.0, 90.0, 80),
        90.0 + 0.12 * x + 1.5 * np.sin(x * 0.7),
    ])
    index = pd.date_range("2026-01-01", periods=len(close), freq="h", tz="UTC")
    frame = pd.DataFrame({
        "open": close,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": 1000.0,
    }, index=index)

    regime, volatility, confidence = "sideways", "stable", 0.9
    live_signals = generate_all_signals(frame, "TEST")
    live_eligible, _ = route_signals(live_signals, regime, volatility)
    live_ranked, _ = rank_candidates(live_eligible, regime, volatility, confidence)

    _, backtest_ranked, _ = generate_ranked_candidates(
        frame, "TEST", regime, volatility, confidence
    )
    assert [s.strategy for s in live_ranked] == [s.strategy for s in backtest_ranked]
    assert [s.side for s in live_ranked] == [s.side for s in backtest_ranked]
