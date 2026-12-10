"""Deterministic quantitative research helpers. These are estimates, not predictions."""
from __future__ import annotations
import math
import pandas as pd

def _num(value, default=0.0):
    try:
        value=float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default

def volatility_forecast(frame, horizon=5):
    close=pd.to_numeric(frame["close"],errors="coerce").dropna()
    if len(close)<65:
        return {"status":"insufficient_data","forecast_horizon_bars":horizon}
    returns=close.pct_change().dropna()
    recent=returns.tail(20)
    baseline=returns.tail(60)
    ewma_var=returns.pow(2).ewm(span=20,adjust=False).mean().iloc[-1]
    ewma_vol=math.sqrt(max(_num(ewma_var),0))*math.sqrt(horizon)
    realized=_num(recent.std(ddof=1))*math.sqrt(horizon)
    high_low=(pd.to_numeric(frame["high"],errors="coerce")-pd.to_numeric(frame["low"],errors="coerce")).tail(14)
    atr_pct=_num(high_low.mean()/close.iloc[-1]*100)
    ratio=realized/max(_num(baseline.std(ddof=1))*math.sqrt(horizon),1e-12)
    return {"status":"complete","forecast_horizon_bars":horizon,"ewma_volatility_pct":round(ewma_vol*100,3),
            "realized_volatility_pct":round(realized*100,3),"atr_pct":round(atr_pct,3),
            "volatility_regime":"expanding" if ratio>1.25 else "contracting" if ratio<.8 else "stable",
            "recent_to_baseline_ratio":round(ratio,3),
            "note":"Historical volatility estimate; not a guaranteed forward forecast."}

def liquidity_proxy(frame):
    close=pd.to_numeric(frame["close"],errors="coerce")
    volume=pd.to_numeric(frame["volume"],errors="coerce").fillna(0)
    dollar_volume=(close*volume).dropna()
    dollar_volume=dollar_volume[dollar_volume.map(math.isfinite)]
    if len(dollar_volume)<20:
        return {"status":"insufficient_data","method":"OHLCV proxy"}
    recent=dollar_volume.tail(20);baseline=dollar_volume.tail(60)
    median=_num(recent.median());ratio=median/max(_num(baseline.median()),1e-12)
    zero_share=float((volume.tail(20)<=0).mean())
    return {"status":"proxy_only","median_dollar_volume":round(median,2),
            "recent_vs_60bar_ratio":round(ratio,3),"zero_volume_share":round(zero_share,3),
            "method":"Close × reported volume; does not measure order-book depth or executable liquidity.",
            "warning":"Not a live bid/ask or market-depth measurement."}

def pattern_recognition(frame):
    if frame is None or len(frame)<4:return {"status":"insufficient_data","patterns":[]}
    data=frame.iloc[:-1] if len(frame)>1 else frame
    if len(data)<3:return {"status":"insufficient_data","patterns":[]}
    a,b=data.iloc[-2],data.iloc[-1]
    ao,ac,ah,al=map(_num,(a.open,a.close,a.high,a.low))
    bo,bc,bh,bl=map(_num,(b.open,b.close,b.high,b.low))
    body=abs(bc-bo);span=max(bh-bl,1e-12);upper=bh-max(bo,bc);lower=min(bo,bc)-bl
    patterns=[]
    if ac<ao and bc>bo and bo<=ac and bc>=ao:patterns.append("bullish_engulfing")
    if ac>ao and bc<bo and bo>=ac and bc<=ao:patterns.append("bearish_engulfing")
    if body/span<=.1:patterns.append("doji")
    if lower>=2*max(body,1e-12) and upper<=body:patterns.append("hammer_like")
    if upper>=2*max(body,1e-12) and lower<=body:patterns.append("shooting_star_like")
    return {"status":"complete","patterns":patterns,"candle_body_to_range":round(body/span,3),
            "note":"Descriptive pattern candidates, not standalone trade signals."}

def execution_quality(fee_rate,spread_bps,slippage_bps):
    fee_bps=max(0.0,_num(fee_rate))*10000
    spread=max(0.0,_num(spread_bps));slippage=max(0.0,_num(slippage_bps))
    return {"status":"estimated","fee_bps_per_side":round(fee_bps,3),
            "spread_bps_per_side":round(spread,3),"slippage_bps_per_side":round(slippage,3),
            "estimated_round_trip_cost_bps":round(2*(fee_bps+spread+slippage),3),
            "note":"Configured cost assumptions only; no order-book or fill data is available."}

def black_swan_risk(anomaly,news):
    anomaly_flag=bool((anomaly or {}).get("anomaly"));headlines=(news or {}).get("risk_headlines",[])
    level="elevated" if anomaly_flag and headlines else "watch" if anomaly_flag or headlines else "normal"
    return {"status":"complete","level":level,"price_anomaly":anomaly_flag,"risk_headline_count":len(headlines),
            "action":"block_new_entries_for_review" if level=="elevated" else "heightened_review" if level=="watch" else "no_flag",
            "note":"Heuristic alert only; it does not predict rare events or verify headline impact."}

def portfolio_allocation(frames,max_weight=.25):
    vol={}
    for symbol,frame in (frames or {}).items():
        close=pd.to_numeric(frame["close"],errors="coerce").dropna()
        if len(close)<30:continue
        sigma=_num(close.pct_change().dropna().tail(60).std(ddof=1))
        if sigma>1e-10:vol[symbol]=sigma
    if not vol:return {"status":"insufficient_data","weights":{},"method":"inverse realized volatility"}
    raw={s:1/v for s,v in vol.items()};total=sum(raw.values())
    weights={s:min(max_weight,raw[s]/total) for s in raw};allocated=sum(weights.values())
    return {"status":"indicative_only","weights":{s:round(w,4) for s,w in weights.items()},
            "allocated_weight":round(allocated,4),"unallocated_weight":round(max(0,1-allocated),4),
            "method":"Capped inverse 60-bar realized volatility; equal currency units assumed.",
            "warning":"Research weights only; not an order or investment recommendation."}

def trade_review(trades,initial_balance=10000.0):
    rows=[t for t in (trades or []) if isinstance(t,dict) and math.isfinite(_num(t.get("pnl"),float("nan")))]
    if not rows:return {"status":"insufficient_data","closed_trades":0,"expectancy":None}
    pnl=[_num(t.get("pnl")) for t in rows];wins=[v for v in pnl if v>0];losses=[v for v in pnl if v<0]
    gross_win=sum(wins);gross_loss=abs(sum(losses));equity=peak=max(_num(initial_balance,10000.0),1e-12);max_dd=0.0;streak=longest=0
    for value in pnl:
        equity+=value;peak=max(peak,equity);max_dd=max(max_dd,(peak-equity)/max(peak,1e-12))
        streak=streak+1 if value<0 else 0;longest=max(longest,streak)
    return {"status":"complete" if len(rows)>=30 else "small_sample","closed_trades":len(rows),
            "win_rate":round(len(wins)/len(rows),4),"expectancy":round(sum(pnl)/len(pnl),4),
            "profit_factor":round(gross_win/gross_loss,3) if gross_loss else None,
            "max_drawdown_on_trade_pnl":round(max_dd,4),"net_return_pct":round(sum(pnl)/max(_num(initial_balance,10000.0),1e-12)*100,3),"longest_loss_streak":longest,
            "note":"Trade-sequence metrics; sample size and chronological order matter."}

def multi_timeframe_analysis(frames_by_timeframe):
    results={}
    for timeframe,frame in (frames_by_timeframe or {}).items():
        close=pd.to_numeric(frame["close"],errors="coerce").dropna()
        if len(close)<55:results[timeframe]={"status":"insufficient_data","regime":"unknown"};continue
        fast=close.ewm(span=20,adjust=False).mean().iloc[-1];slow=close.ewm(span=50,adjust=False).mean().iloc[-1]
        results[timeframe]={"status":"complete","regime":"bullish" if fast>slow else "bearish" if fast<slow else "sideways"}
    usable=[v["regime"] for v in results.values() if v["status"]=="complete"]
    if not usable:return {"status":"insufficient_data","timeframes":results,"alignment":"unknown"}
    counts={label:usable.count(label) for label in set(usable)};alignment=max(counts,key=counts.get)
    return {"status":"complete","timeframes":results,"alignment":alignment,
            "agreement":round(counts[alignment]/len(usable),3),
            "note":"EMA20/EMA50 alignment across supplied completed candles; timeframes are not independent."}


def volatility_risk_multiplier(forecast):
    """Only throttle configured risk down; never increase above the broker base risk."""
    if (forecast or {}).get("status")!="complete":return 0.5
    if forecast.get("volatility_regime")=="expanding":return 0.5
    if _num(forecast.get("atr_pct"))>3.0:return 0.75
    return 1.0
