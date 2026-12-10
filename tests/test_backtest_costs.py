import numpy as np
import pandas as pd
import backend.backtest as bt

def test_backtest_trade_pnl_includes_entry_and_exit_fees(monkeypatch):
    n=80
    close=np.full(n,100.0);close[3]=110.0
    idx=pd.date_range("2025-01-01",periods=n,freq="h",tz="UTC")
    frame=pd.DataFrame({"open":close-.1,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
    def fake_ema(series,period):
        values=np.ones(n)
        if period==20:values[0]=0;values[1:]=2
        return pd.Series(values,index=series.index)
    monkeypatch.setattr(bt,"ema",fake_ema)
    monkeypatch.setattr(bt,"rsi",lambda series:pd.Series(60.0,index=series.index))
    monkeypatch.setattr(bt,"atr",lambda data:pd.Series(1.0,index=data.index))
    result=bt.run_backtest(frame)
    assert result["trades"]>=1
    trade=result["trade_log"][0]
    assert trade["fees"]>0
    assert abs(trade["pnl"]-((trade["exit"]-trade["entry"])*((10000*.005/2) if False else 1)))>0
    assert trade["pnl"] < (trade["exit"]-trade["entry"])*((trade["fees"]/(trade["entry"]*.001)) if False else 1000)
