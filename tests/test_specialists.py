import numpy as np
import pandas as pd
from backend.specialists import market_regime, anomaly_detection, correlation_analysis, news_analysis, sentiment_analysis, position_supervisor
from backend.paper import Position

def frame_from_close(close, volume=None):
    idx=pd.date_range("2025-01-01",periods=len(close),freq="h",tz="UTC")
    c=pd.Series(close,index=idx,dtype=float)
    return pd.DataFrame({"open":c,"high":c+1,"low":c-1,"close":c,"volume":volume or [100.0]*len(c)},index=idx)

def test_market_regime_returns_known_label():
    f=frame_from_close(np.linspace(100,160,100))
    result=market_regime(f)
    assert result["status"]=="complete"
    assert result["regime"]=="bullish"

def test_anomaly_detection_flags_extreme_return():
    values=[100.0]*49+[150.0]
    f=frame_from_close(values)
    result=anomaly_detection(f)
    assert result["status"]=="complete"
    assert result["anomaly"] is True

def test_correlation_analysis_detects_identical_returns():
    a=frame_from_close(np.linspace(100,150,60))
    b=frame_from_close(np.linspace(50,75,60))
    result=correlation_analysis({"A":a,"B":b})
    assert result["pairs"][0]["correlation"]>.99
    assert result["pairs"][0]["high_correlation"] is True

def test_news_and_sentiment_are_transparent():
    items=[{"title":"Bitcoin rally amid strong growth","link":"https://example.com"},
           {"title":"Market crash after major hack","link":"https://example.com"}]
    assert news_analysis(items)["headline_count"]==2
    assert sentiment_analysis(items)["sample_size"]==2
    assert sentiment_analysis(items)["label"]=="neutral"

def test_position_supervisor_only_advises():
    f=frame_from_close(np.linspace(100,70,100))
    p=Position("BTC/USD","long",1,100,90,120,100,0,"2025-01-01T00:00:00Z","test")
    result=position_supervisor(p,f)
    assert result["action"]=="review_exit"
    assert result["automatic_close"] is False


def test_position_supervisor_requires_dual_confirmation_for_automatic_paper_exit():
    f=frame_from_close(np.linspace(100,70,100))
    p=Position("BTC/USD","long",1,100,80,130,100,0,"2025-01-01T00:00:00Z","test")
    result=position_supervisor(p,f,{"side":"short"})
    assert result["adverse_trend"] is True
    assert result["opposite_signal"] is True
    assert result["automatic_exit_eligible"] is True
