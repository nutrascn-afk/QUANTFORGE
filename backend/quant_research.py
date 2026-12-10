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
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce").dropna()
    if len(close)<65:
        return {"status":"insufficient_data","forecast_horizon_bars":horizon}
    returns=close.pct_change().dropna()
    recent=returns.tail(20)
    baseline=returns.tail(60)
    ewma_var=returns.pow(2).ewm(span=20,adjust=False).mean().iloc[-1]
    ewma_vol=math.sqrt(max(_num(ewma_var),0))*math.sqrt(horizon)
    realized=_num(recent.std(ddof=1))*math.sqrt(horizon)
    high_low=(pd.to_numeric(data["high"],errors="coerce")-pd.to_numeric(data["low"],errors="coerce")).tail(14)
    atr_pct=_num(high_low.mean()/close.iloc[-1]*100)
    ratio=realized/max(_num(baseline.std(ddof=1))*math.sqrt(horizon),1e-12)
    return {"status":"complete","forecast_horizon_bars":horizon,"ewma_volatility_pct":round(ewma_vol*100,3),
            "realized_volatility_pct":round(realized*100,3),"atr_pct":round(atr_pct,3),
            "volatility_regime":"expanding" if ratio>1.25 else "contracting" if ratio<.8 else "stable",
            "recent_to_baseline_ratio":round(ratio,3),
            "note":"Historical volatility estimate; not a guaranteed forward forecast."}

def liquidity_proxy(frame):
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce")
    volume=pd.to_numeric(data["volume"],errors="coerce").fillna(0)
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
        data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
        close=pd.to_numeric(data["close"],errors="coerce").dropna()
        if len(close)<55:results[timeframe]={"status":"insufficient_data","regime":"unknown"};continue
        fast=close.ewm(span=20,adjust=False).mean().iloc[-1];slow=close.ewm(span=50,adjust=False).mean().iloc[-1]
        results[timeframe]={"status":"complete","regime":"bullish" if fast>slow else "bearish" if fast<slow else "sideways"}
    usable=[v["regime"] for v in results.values() if v["status"]=="complete"]
    if not usable:return {"status":"insufficient_data","timeframes":results,"alignment":"unknown"}
    counts={label:usable.count(label) for label in set(usable)};alignment=max(counts,key=counts.get)
    return {"status":"complete","timeframes":results,"alignment":alignment,
            "agreement":round(counts[alignment]/len(usable),3),
            "note":"EMA20/EMA50 alignment across supplied completed candles; timeframes are not independent."}



def risk_throttle(volatility, anomaly=None, black_swan=None):
    """Conservative deterministic risk multiplier; never increases configured base risk."""
    level=(black_swan or {}).get("level","normal")
    expanding=(volatility or {}).get("volatility_regime")=="expanding"
    ratio=_num((volatility or {}).get("recent_to_baseline_ratio"),1.0)
    if bool((anomaly or {}).get("anomaly")) or level=="elevated":
        return {"status":"blocked","risk_multiplier":0.0,"reason":"Anomaly or elevated event-risk flag."}
    if expanding and ratio>=1.5:
        return {"status":"throttled","risk_multiplier":0.25,"reason":"Volatility expansion above 1.5x baseline."}
    if expanding:
        return {"status":"throttled","risk_multiplier":0.5,"reason":"Volatility expansion; position risk halved."}
    if level=="watch":
        return {"status":"throttled","risk_multiplier":0.5,"reason":"Elevated event or anomaly watch."}
    return {"status":"normal","risk_multiplier":1.0,"reason":"Base risk budget retained; never increased."}


def derive_timeframe_frames(frame, source_timeframe="1h"):
    """Build higher-timeframe OHLCV bars from the same feed; never fetch synthetic data."""
    if frame is None or frame.empty or not isinstance(frame.index, pd.DatetimeIndex):
        return {source_timeframe: frame} if frame is not None else {}
    base=(frame.iloc[:-1] if len(frame)>1 else frame).sort_index()
    result={source_timeframe:base}
    rules={"15m":["1h","4h","1D"],"30m":["2h","4h","1D"],
           "1h":["4h","1D"],"2h":["4h","1D"],"4h":["1D"],"1d":[],"1D":[]}
    for rule in rules.get(source_timeframe,["4h","1D"]):
        try:
            higher=base.resample(rule).agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna()
            if not higher.empty:
                result[rule]=higher
        except (KeyError,ValueError):
            continue
    return result


def historical_scenario_analysis(frame, horizon=5):
    """Empirical forward-return frequencies conditional on the current EMA regime, not a forecast."""
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce").dropna()
    if len(close)<80:
        return {"status":"insufficient_data","horizon_bars":horizon,"sample_size":0}
    fast=close.ewm(span=20,adjust=False).mean()
    slow=close.ewm(span=50,adjust=False).mean()
    regime=pd.Series("sideways",index=close.index)
    regime.loc[fast>slow]="bullish"
    regime.loc[fast<slow]="bearish"
    current=regime.iloc[-2] if len(regime)>1 else regime.iloc[-1]
    forward=close.shift(-int(horizon))/close-1
    sample=forward.loc[regime.eq(current)].dropna().tail(500)
    if len(sample)<20:
        return {"status":"insufficient_sample","current_regime":str(current),"horizon_bars":horizon,"sample_size":len(sample)}
    return {"status":"historical_conditional_statistics","current_regime":str(current),
            "horizon_bars":horizon,"sample_size":int(len(sample)),
            "historical_positive_frequency":round(float((sample>0).mean()),4),
            "historical_negative_frequency":round(float((sample<0).mean()),4),
            "median_forward_return_pct":round(float(sample.median()*100),3),
            "q10_forward_return_pct":round(float(sample.quantile(.1)*100),3),
            "q90_forward_return_pct":round(float(sample.quantile(.9)*100),3),
            "warning":"Historical conditional frequencies, not calibrated probabilities or a prediction."}


def monte_carlo_trade_paths(trades, simulations=1000, seed=7, initial_balance=10000.0):
    """Bootstrap closed paper-trade P/L values to estimate path dispersion."""
    import random
    pnl=[_num(t.get("pnl"),float("nan")) for t in (trades or []) if isinstance(t,dict)]
    pnl=[x for x in pnl if math.isfinite(x)]
    if len(pnl)<20:
        return {"status":"insufficient_data","trade_count":len(pnl),"simulations":0}
    rng=random.Random(seed);finals=[];drawdowns=[]
    count=max(100,min(int(simulations),5000))
    for _ in range(count):
        equity=float(initial_balance);peak=equity;worst=0.0
        for _step in range(len(pnl)):
            equity+=rng.choice(pnl);peak=max(peak,equity)
            worst=max(worst,(peak-equity)/max(peak,1e-12))
        finals.append(equity);drawdowns.append(worst)
    finals.sort();drawdowns.sort()
    q=lambda values,p:values[min(len(values)-1,max(0,int((len(values)-1)*p)))]
    return {"status":"complete","trade_count":len(pnl),"simulations":count,
            "final_equity_p10":round(q(finals,.1),2),"final_equity_median":round(q(finals,.5),2),
            "final_equity_p90":round(q(finals,.9),2),"max_drawdown_p90":round(q(drawdowns,.9),4),
            "probability_below_initial":round(sum(x<initial_balance for x in finals)/len(finals),4),
            "warning":"Bootstrap sensitivity analysis assumes the observed trade P/L sample is representative; not a forecast."}


def walk_forward_validation(frame, params, initial_balance=10000.0, fee_rate=.001,
                            spread_bps=2, slippage_bps=3, risk_fraction=.005, folds=4):
    """Sequential out-of-sample folds using fixed parameters; no fitting on test folds."""
    from .backtest import run_backtest
    data=frame.copy()
    if len(data)<240:
        return {"status":"insufficient_data","folds":[]}
    count=max(2,min(int(folds),8));fold_size=len(data)//(count+1);results=[]
    if fold_size<60:
        return {"status":"insufficient_data","folds":[]}
    for index in range(1,count+1):
        start=index*fold_size;end=min((index+1)*fold_size,len(data))
        test=data.iloc[start:end]
        if len(test)<60:continue
        metrics=run_backtest(test,initial_balance,fee_rate,spread_bps,slippage_bps,risk_fraction,**params)
        results.append({"fold":index,"bars":len(test),"return_pct":metrics["return_pct"],
                        "trades":metrics["trades"],"win_rate":metrics["win_rate"],
                        "max_drawdown":metrics["max_drawdown"]})
    if not results:return {"status":"insufficient_data","folds":[]}
    returns=[x["return_pct"] for x in results]
    return {"status":"complete","folds":results,"average_return_pct":round(sum(returns)/len(returns),3),
            "positive_folds":sum(x>0 for x in returns),"fold_count":len(results),
            "warning":"Fixed-parameter sequential evaluation; it does not optimize parameters and each fold resets simulated capital."}
