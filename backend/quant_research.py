"""Deterministic quantitative research helpers. These are estimates, not predictions."""
from __future__ import annotations
import math
from datetime import datetime, timezone, timedelta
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

def _order_book_metrics(order_book, depth_levels=10):
    """Validate a two-sided public book and derive spread, depth and imbalance."""
    if not isinstance(order_book, dict):
        return None
    try:
        def levels(rows):
            valid=[]
            for row in (rows or [])[:max(1, int(depth_levels))]:
                if not isinstance(row, (list, tuple)) or len(row)<2:
                    continue
                price=float(row[0]);quantity=float(row[1])
                if math.isfinite(price) and math.isfinite(quantity) and price>0 and quantity>0:
                    valid.append((price,quantity))
            return valid
        bids=sorted(levels(order_book.get("bids")), key=lambda item:item[0], reverse=True)
        asks=sorted(levels(order_book.get("asks")), key=lambda item:item[0])
        if not bids or not asks:
            return {"invalid":True,"reason":"Order book is missing a valid bid or ask side."}
        bid,ask=bids[0][0],asks[0][0]
        if bid<=0 or ask<=bid:
            return {"invalid":True,"reason":"Order book has crossed or invalid best prices."}
        mid=(bid+ask)/2
        bid_depth=sum(price*qty for price,qty in bids)
        ask_depth=sum(price*qty for price,qty in asks)
        total=bid_depth+ask_depth
        within=lambda price: abs(price-mid)/mid*10000<=50
        bid_depth_50=sum(price*qty for price,qty in bids if within(price))
        ask_depth_50=sum(price*qty for price,qty in asks if within(price))
        return {
            "best_bid":bid,"best_ask":ask,"mid_price":mid,
            "spread_bps":(ask-bid)/mid*10000,
            "bid_depth_quote":bid_depth,"ask_depth_quote":ask_depth,
            "depth_imbalance":(bid_depth-ask_depth)/total if total>0 else 0.0,
            "bid_depth_50bps_quote":bid_depth_50,
            "ask_depth_50bps_quote":ask_depth_50,
            "depth_levels_per_side":min(len(bids),len(asks)),
        }
    except (TypeError, ValueError, OverflowError, IndexError):
        return {"invalid":True,"reason":"Order book contains malformed numeric levels."}


def liquidity_proxy(frame, order_book=None):
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce")
    volume=pd.to_numeric(data["volume"],errors="coerce").fillna(0)
    dollar_volume=(close*volume).dropna()
    dollar_volume=dollar_volume[dollar_volume.map(math.isfinite)]
    if len(dollar_volume)<20:
        return {"status":"insufficient_data","method":"OHLCV turnover and optional order-book depth"}
    recent=dollar_volume.tail(20);baseline=dollar_volume.tail(60)
    median=_num(recent.median());ratio=median/max(_num(baseline.median()),1e-12)
    zero_share=float((volume.tail(20)<=0).mean())
    book=_order_book_metrics(order_book)
    base={"median_dollar_volume":round(median,2),
          "recent_vs_60bar_ratio":round(ratio,3),"zero_volume_share":round(zero_share,3)}
    if book and book.get("invalid"):
        return {"status":"invalid_data",**base,"detail":book["reason"],
                "method":"Validated public order-book snapshot plus OHLCV turnover"}
    if book:
        return {"status":"complete",**base,
            **{key:round(value,8 if key in {"best_bid","best_ask","mid_price"} else
                            6 if key=="depth_imbalance" else 3 if key=="spread_bps" else 2)
               for key,value in book.items()},
            "method":"Live public top-of-book spread and multi-level quote depth plus reported OHLCV turnover.",
            "warning":"A point-in-time public book can change immediately; depth is not a guaranteed fill."}
    return {"status":"proxy_only",**base,
            "method":"Close × reported volume; no order-book depth was supplied.",
            "warning":"OHLCV turnover is a liquidity proxy, not executable market depth."}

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

def execution_quality(fee_rate,spread_bps,slippage_bps,order_book=None,trade_history=None):
    fee_bps=max(0.0,_num(fee_rate))*10000
    configured_spread=max(0.0,_num(spread_bps))
    slippage=max(0.0,_num(slippage_bps))
    book=_order_book_metrics(order_book)
    if book and book.get("invalid"):
        return {"status":"invalid_data","detail":book["reason"]}
    observed_spread=book.get("spread_bps") if book else None
    spread=max(0.0,_num(observed_spread,configured_spread))
    paper_fees=[]
    for trade in (trade_history or [])[-100:]:
        if not isinstance(trade,dict):
            continue
        quantity=_num(trade.get("quantity"))
        entry=_num(trade.get("entry"))
        exit_price=_num(trade.get("exit"))
        fees=_num(trade.get("fees"),float("nan"))
        notional=(entry+exit_price)*quantity/2
        if quantity>0 and notional>0 and math.isfinite(fees) and fees>=0:
            paper_fees.append(fees/notional*10000)
    result={"status":"complete" if book else "estimated",
            "fee_bps_per_side":round(fee_bps,3),
            "spread_bps_per_side":round(spread,3),
            "spread_source":"observed_public_order_book" if book else "configured_assumption",
            "slippage_bps_per_side":round(slippage,3),
            "slippage_source":"configured_paper_model_assumption",
            "estimated_round_trip_cost_bps":round(2*(fee_bps+spread+slippage),3),
            "paper_closed_trade_observations":len(paper_fees),
            "median_observed_paper_fee_bps":round(float(pd.Series(paper_fees).median()),3) if paper_fees else None,
            "note":"Observed top-of-book spread when supplied; commissions are audited from closed paper trades. Slippage remains a configured paper-model assumption, not a live fill measurement."}
    if book:
        result.update({key:round(value,8 if key in {"best_bid","best_ask","mid_price"} else
                                      6 if key=="depth_imbalance" else 3 if key=="spread_bps" else 2)
                       for key,value in book.items()})
    return result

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



def risk_throttle(volatility, anomaly=None, black_swan=None, trade_history=None, now=None):
    """Conservative deterministic risk multiplier; never increases configured base risk."""
    level=(black_swan or {}).get("level","normal")
    expanding=(volatility or {}).get("volatility_regime")=="expanding"
    ratio=_num((volatility or {}).get("recent_to_baseline_ratio"),1.0)
    if bool((anomaly or {}).get("anomaly")) or level=="elevated":
        return {"status":"blocked","risk_multiplier":0.0,"reason":"Anomaly or elevated event-risk flag.","loss_streak":0}
    multiplier=1.0
    reasons=[]
    if expanding and ratio>=1.5:
        multiplier=min(multiplier,0.25);reasons.append("Volatility expansion above 1.5x baseline.")
    elif expanding:
        multiplier=min(multiplier,0.5);reasons.append("Volatility expansion; position risk halved.")
    if level=="watch":
        multiplier=min(multiplier,0.5);reasons.append("Elevated event or anomaly watch.")
    streak=0
    for trade in reversed(list(trade_history or [])[-20:]):
        if _num(trade.get("pnl"))<0:
            streak+=1
        else:
            break
    if streak>=5:
        latest=list(trade_history or [])[-1] if trade_history else {}
        closed_at=latest.get("closed_at") if isinstance(latest,dict) else None
        try:
            last_loss=datetime.fromisoformat(str(closed_at).replace("Z","+00:00"))
            if last_loss.tzinfo is None:
                last_loss=last_loss.replace(tzinfo=timezone.utc)
            current_time = now or datetime.now(timezone.utc)
            if current_time.tzinfo is None:
                current_time = current_time.replace(tzinfo=timezone.utc)
            else:
                current_time = current_time.astimezone(timezone.utc)
            cooldown_remaining=timedelta(hours=24)-(current_time-last_loss.astimezone(timezone.utc))
        except (TypeError,ValueError,OverflowError):
            cooldown_remaining=timedelta(hours=24)
        if cooldown_remaining.total_seconds()>0:
            return {"status":"blocked","risk_multiplier":0.0,
                    "reason":"Five consecutive losses; 24-hour cooling-off period active.",
                    "loss_streak":streak,
                    "cooldown_remaining_seconds":int(cooldown_remaining.total_seconds())}
        multiplier=min(multiplier,0.25)
        reasons.append("Five-loss cooldown elapsed; risk capped at 25% until a profitable close resets the streak.")
    elif streak>=3:
        multiplier=min(multiplier,0.5)
        reasons.append("Three or more consecutive closed losses; risk halved.")
    return {"status":"throttled" if multiplier<1 else "normal",
            "risk_multiplier":multiplier,
            "reason":" ".join(reasons) if reasons else "Base risk budget retained; never increased.",
            "loss_streak":streak}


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
    current=regime.iloc[-1]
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
            "probability_below_80pct_initial":round(sum(x<initial_balance*.8 for x in finals)/len(finals),4),
            "probability_below_50pct_initial":round(sum(x<initial_balance*.5 for x in finals)/len(finals),4),
            "warning":"Bootstrap sensitivity analysis assumes the observed trade P/L sample is representative; not a forecast."}


def walk_forward_validation(frame, params, initial_balance=10000.0, fee_rate=.001,
                            spread_bps=2, slippage_bps=3, risk_fraction=.005, folds=4):
    """Evaluate sequential OOS folds with pre-fold history available for indicators.

    Trading and performance accounting start exactly at each fold boundary,
    while the backtest receives only data up to that fold's end. This preserves
    indicator warm-up without allowing future bars into an earlier fold.
    Parameters remain fixed (no fitting on test folds) and simulated capital
    resets per fold.
    """
    from .backtest import run_backtest
    data=frame.copy()
    if len(data)<240:
        return {"status":"insufficient_data","folds":[]}
    count=max(2,min(int(folds),8));fold_size=len(data)//(count+1);results=[]
    if fold_size<60:
        return {"status":"insufficient_data","folds":[]}
    fold_params=dict(params or {})
    # evaluation_start is controlled by this validator, never by caller params.
    fold_params.pop("evaluation_start",None)
    for index in range(1,count+1):
        start=index*fold_size;end=min((index+1)*fold_size,len(data))
        test=data.iloc[start:end]
        if len(test)<60:continue
        history=data.iloc[:end]
        metrics=run_backtest(
            history,initial_balance,fee_rate,spread_bps,slippage_bps,
            risk_fraction,evaluation_start=start,**fold_params
        )
        results.append({
            "fold":index,"bars":len(test),"warmup_bars":start,
            "oos_start":str(test.index[0]),"oos_end":str(test.index[-1]),
            "return_pct":metrics["return_pct"],"trades":metrics["trades"],
            "win_rate":metrics["win_rate"],"max_drawdown":metrics["max_drawdown"],
        })
    if not results:return {"status":"insufficient_data","folds":[]}
    returns=[x["return_pct"] for x in results]
    return {"status":"complete","folds":results,"average_return_pct":round(sum(returns)/len(returns),3),
            "positive_folds":sum(x>0 for x in returns),"fold_count":len(results),
            "evaluation":"Out-of-sample trading only; each fold uses strictly prior history for indicator warm-up.",
            "warning":"Fixed-parameter sequential evaluation; it does not optimize parameters and each fold resets simulated capital."}


def order_flow_analysis(order_book, depth_levels=10):
    """Analyze a public order-book snapshot when a provider actually supplies one."""
    if not isinstance(order_book,dict):
        return {"status":"unavailable","detail":"No order-book snapshot is available for this market/provider."}
    bids=order_book.get("bids") or [];asks=order_book.get("asks") or []
    if not bids or not asks:
        return {"status":"unavailable","detail":"Order book has no two-sided depth."}
    try:
        best_bid=max(float(row[0]) for row in bids if len(row)>=2)
        best_ask=min(float(row[0]) for row in asks if len(row)>=2)
        if best_bid<=0 or best_ask<=best_bid:
            raise ValueError("Invalid bid/ask book.")
        bid_depth=sum(float(row[0])*float(row[1]) for row in bids[:depth_levels] if len(row)>=2 and float(row[1])>0)
        ask_depth=sum(float(row[0])*float(row[1]) for row in asks[:depth_levels] if len(row)>=2 and float(row[1])>0)
        total=bid_depth+ask_depth
        mid=(best_bid+best_ask)/2
        imbalance=(bid_depth-ask_depth)/total if total>0 else 0.0
        return {"status":"complete","best_bid":best_bid,"best_ask":best_ask,"mid_price":round(mid,8),
                "spread_bps":round((best_ask-best_bid)/mid*10000,3),
                "bid_depth_quote":round(bid_depth,2),"ask_depth_quote":round(ask_depth,2),
                "depth_imbalance":round(imbalance,4),"levels_per_side":depth_levels,
                "note":"Read-only public order-book snapshot; depth can change immediately and is not an execution guarantee."}
    except (TypeError,ValueError,IndexError):
        return {"status":"invalid_data","detail":"Provider returned an invalid order-book snapshot."}


def predictive_direction_model(frame, horizon=5):
    """Chronological logistic model with a separate Platt calibration window and untouched test fold."""
    import numpy as np
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    if data is None or len(data)<220:
        return {"status":"insufficient_data","horizon_bars":horizon,"sample_size":0}
    close=pd.to_numeric(data["close"],errors="coerce")
    high=pd.to_numeric(data["high"],errors="coerce")
    low=pd.to_numeric(data["low"],errors="coerce")
    volume=pd.to_numeric(data["volume"],errors="coerce").fillna(0)
    returns=close.pct_change()
    ema20=close.ewm(span=20,adjust=False).mean()
    ema50=close.ewm(span=50,adjust=False).mean()
    features=pd.DataFrame({
        "return_1":returns,"return_5":close.pct_change(5),
        "return_20":close.pct_change(20),"volatility_20":returns.rolling(20).std(),
        "ema_gap":(ema20-ema50)/close.replace(0,np.nan),
        "range_pct":(high-low)/close.replace(0,np.nan),
        "volume_change":volume/(volume.rolling(20).median().replace(0,np.nan))-1,
    },index=data.index)
    horizon=max(1,min(int(horizon),50))
    forward=close.shift(-horizon)/close-1
    target=(forward>0).astype(float).where(forward.notna())
    samples=features.join([target.rename("target"),forward.rename("forward_return")]).replace([np.inf,-np.inf],np.nan).dropna()
    current=features.replace([np.inf,-np.inf],np.nan).dropna()
    if len(samples)<150 or current.empty:
        return {"status":"insufficient_sample","horizon_bars":horizon,"sample_size":len(samples)}
    x=samples[features.columns].to_numpy(dtype=float)
    y=samples["target"].to_numpy(dtype=float)
    test_start=max(100,min(len(x)-30,int(len(x)*.70)))
    calibration_start=max(80,int(test_start*.80))
    purge=horizon
    train_end=calibration_start-purge
    calibration_end=test_start-purge
    if train_end<80 or calibration_end-calibration_start<20 or len(x)-test_start<30:
        return {"status":"insufficient_calibration_sample","horizon_bars":horizon,"sample_size":len(samples)}
    def fit(x_train,y_train):
        mean=x_train.mean(axis=0);scale=x_train.std(axis=0)
        scale=np.where(scale<1e-9,1.0,scale)
        z=(x_train-mean)/scale;weights=np.zeros(z.shape[1]);bias=0.0
        for _ in range(600):
            p=1/(1+np.exp(-np.clip(z@weights+bias,-30,30)))
            error=p-y_train
            weights-=.08*((z.T@error)/len(z)+.02*weights)
            bias-=.08*float(error.mean())
        return mean,scale,weights,bias
    def raw_probability(x_values,model):
        mean,scale,weights,bias=model
        z=(x_values-mean)/scale
        return 1/(1+np.exp(-np.clip(z@weights+bias,-30,30)))
    def logit(probability):
        p=np.clip(probability,1e-6,1-1e-6)
        return np.log(p/(1-p))
    def fit_platt(raw,y_cal):
        logits=logit(raw);slope=1.0;intercept=0.0
        for _ in range(800):
            calibrated=1/(1+np.exp(-np.clip(slope*logits+intercept,-30,30)))
            error=calibrated-y_cal
            slope-=.03*(float(np.mean(error*logits))+.001*slope)
            intercept-=.03*float(np.mean(error))
        return float(slope),float(intercept)
    # Purge the final horizon observations at each boundary: their forward labels
    # would otherwise overlap the next chronological partition.
    base_model=fit(x[:train_end],y[:train_end])
    calibration_raw=raw_probability(x[calibration_start:calibration_end],base_model)
    platt=fit_platt(calibration_raw,y[calibration_start:calibration_end])
    def calibrated(raw):
        return 1/(1+np.exp(-np.clip(platt[0]*logit(raw)+platt[1],-30,30)))
    test_raw=raw_probability(x[test_start:],base_model)
    test_p=calibrated(test_raw)
    test_y=y[test_start:]
    accuracy=float(((test_p>=.5)==test_y).mean())
    brier=float(np.mean((test_p-test_y)**2))
    prevalence=float(np.mean(y[:train_end]))
    baseline_brier=float(np.mean((prevalence-test_y)**2))
    bins=[]
    for lower in np.linspace(0,0.8,5):
        upper=lower+0.2
        mask=(test_p>=lower)&((test_p<upper) if upper<1 else (test_p<=upper))
        if mask.any():
            bins.append({"lower":round(float(lower),2),"upper":round(float(upper),2),
                         "mean_probability":round(float(test_p[mask].mean()),4),
                         "observed_frequency":round(float(test_y[mask].mean()),4),
                         "samples":int(mask.sum())})
    ece=sum(item["samples"]*abs(item["mean_probability"]-item["observed_frequency"]) for item in bins)/max(len(test_y),1)
    latest_raw=raw_probability(current.iloc[-1].to_numpy(dtype=float).reshape(1,-1),base_model)[0]
    probability=float(calibrated(np.asarray([latest_raw]))[0])
    momentum_index=list(features.columns).index("return_20")
    momentum_prediction=(x[test_start:,momentum_index]>0).astype(float)
    momentum_accuracy=float((momentum_prediction==test_y).mean())
    logistic_vote=1.0 if probability>=0.5 else 0.0
    momentum_vote=1.0 if float(current.iloc[-1]["return_20"])>0 else 0.0
    logistic_skill=max(0.0,accuracy-0.5)
    momentum_skill=max(0.0,momentum_accuracy-0.5)
    skill_total=logistic_skill+momentum_skill
    logistic_weight=logistic_skill/skill_total if skill_total>1e-9 else 0.5
    momentum_weight=1.0-logistic_weight
    ensemble_score=logistic_weight*logistic_vote+momentum_weight*momentum_vote
    ensemble_direction="up" if ensemble_score>=0.55 else "down" if ensemble_score<=0.45 else "mixed"
    drift_rows=[]
    reference=x[:train_end]
    recent=x[-min(60,len(x)):]
    for column_index,column_name in enumerate(features.columns):
        expected=reference[:,column_index];observed=recent[:,column_index]
        cuts=np.unique(np.quantile(expected,np.linspace(0,1,11)))
        if len(cuts)<3:
            continue
        cuts[0],cuts[-1]=-np.inf,np.inf
        expected_counts=np.histogram(expected,bins=cuts)[0].astype(float)
        observed_counts=np.histogram(observed,bins=cuts)[0].astype(float)
        expected_share=np.maximum(expected_counts/max(expected_counts.sum(),1),1e-4)
        observed_share=np.maximum(observed_counts/max(observed_counts.sum(),1),1e-4)
        psi=float(np.sum((observed_share-expected_share)*np.log(observed_share/expected_share)))
        drift_rows.append({"feature":column_name,"psi":round(psi,4)})
    drift_score=float(np.mean([item["psi"] for item in drift_rows])) if drift_rows else 0.0
    drift_status="high" if drift_score>=.25 else "moderate" if drift_score>=.10 else "normal"

    # Historical return distribution supplies an uncertainty band, not a price promise.
    training_moves=samples["forward_return"].iloc[:train_end].astype(float)
    q10,q50,q90=(float(training_moves.quantile(q)) for q in (.10,.50,.90))
    expected_move=float(training_moves.mean())
    latest_close=float(close.iloc[-1])
    true_range=pd.concat([
        (high-low).abs(),
        (high-close.shift(1)).abs(),
        (low-close.shift(1)).abs(),
    ],axis=1).max(axis=1)
    atr_value=float(true_range.rolling(14).mean().iloc[-1])
    atr_value=atr_value if math.isfinite(atr_value) and atr_value>0 else max(latest_close*0.005,1e-12)
    support_window=low.iloc[:-1].tail(20)
    resistance_window=high.iloc[:-1].tail(20)
    support=float(support_window.min()) if len(support_window) else float(low.min())
    resistance=float(resistance_window.max()) if len(resistance_window) else float(high.max())
    supports_below=support_window[support_window<latest_close]
    resistances_above=resistance_window[resistance_window>latest_close]
    nearest_support=float(supports_below.max()) if len(supports_below) else latest_close-1.5*atr_value
    nearest_resistance=float(resistances_above.min()) if len(resistances_above) else latest_close+1.5*atr_value
    invalidation=(max(nearest_support,latest_close-1.5*atr_value) if probability>=.5
                  else min(nearest_resistance,latest_close+1.5*atr_value))
    interval_width=q90-q10
    uncertainty_atr=abs(interval_width*latest_close)/atr_value
    uncertainty_label="high" if uncertainty_atr>=4 else "moderate" if uncertainty_atr>=2 else "contained"
    volume_baseline=volume.iloc[:-1].tail(60)
    volume_mean=float(volume_baseline.mean()) if len(volume_baseline) else 0.0
    volume_std=float(volume_baseline.std(ddof=1)) if len(volume_baseline)>1 else 0.0
    volume_z=(float(volume.iloc[-1])-volume_mean)/volume_std if volume_std>1e-12 else 0.0
    prior_high=float(high.iloc[:-1].tail(20).max()) if len(high)>20 else float(high.max())
    prior_low=float(low.iloc[:-1].tail(20).min()) if len(low)>20 else float(low.min())
    breakout=("up" if latest_close>prior_high else "down" if latest_close<prior_low else "none")
    quality=("supported_oos" if brier<baseline_brier and drift_status!="high" and len(test_y)>=50
             else "experimental_only")
    return {"status":"complete","model":"regularized_logistic_regression",
        "horizon_bars":int(horizon),"sample_size":int(len(samples)),
        "train_samples":int(train_end),"calibration_samples":int(calibration_end-calibration_start),
        "test_samples":int(len(x)-test_start),"purged_bars_per_boundary":int(purge),
        "probability_up":round(probability,4),"probability_down":round(1-probability,4),
        "probability_strength":round(abs(probability-.5)*2,4),
        "model_direction":"up" if probability>=.55 else "down" if probability<=.45 else "uncertain",
        "forecast_quality":quality,
        "forecast_price_reference":round(latest_close,8),
        "expected_return_pct":round(expected_move*100,4),
        "return_interval_pct":{"q10":round(q10*100,4),"median":round(q50*100,4),"q90":round(q90*100,4)},
        "forecast_price_interval":{"q10":round(latest_close*(1+q10),8),
            "median":round(latest_close*(1+q50),8),"q90":round(latest_close*(1+q90),8)},
        "uncertainty":{"label":uncertainty_label,"interval_width_pct":round(interval_width*100,4),
            "interval_width_atr":round(uncertainty_atr,3)},
        "invalidation":{"price":round(invalidation,8),"method":"20-bar support/resistance constrained by 1.5 ATR",
            "side":"below" if probability>=.5 else "above"},
        "technical_context":{"atr_14":round(atr_value,8),"support_20":round(support,8),
            "resistance_20":round(resistance,8),"volume_z_60":round(volume_z,3),
            "breakout_20":breakout,"return_5_pct":round(float(current.iloc[-1]["return_5"])*100,4),
            "return_20_pct":round(float(current.iloc[-1]["return_20"])*100,4)},
        "out_of_sample_accuracy":round(accuracy,4),"out_of_sample_brier":round(brier,4),
        "baseline_brier":round(baseline_brier,4),"expected_calibration_error":round(float(ece),4),
        "model_comparison":{"logistic_calibrated_accuracy":round(accuracy,4),
            "simple_momentum_accuracy":round(momentum_accuracy,4),
            "momentum_baseline":"sign of 20-bar return; not a calibrated probability"},
        "research_ensemble":{"direction":ensemble_direction,"directional_score":round(ensemble_score,4),
            "weights":{"logistic":round(logistic_weight,4),"momentum":round(momentum_weight,4)},
            "holdout_accuracies":{"logistic":round(accuracy,4),"momentum":round(momentum_accuracy,4)},
            "weighting":"Normalized positive out-of-sample accuracy skill above 50%; equal weights when neither model shows positive skill.",
            "warning":"Directional research ensemble only; score is not a probability and is not connected to trade execution."},
        "calibration_bins":bins,"calibration_status":"platt_calibrated_chronological_holdout",
        "drift":{"status":drift_status,"mean_population_stability_index":round(drift_score,4),
                 "features":drift_rows,"window_samples":int(len(recent))},
        "warning":"Experimental calibrated logistic model using a chronological calibration window and untouched test fold. Calibration can decay under regime drift; not a trade instruction."}



def portfolio_stress_test(positions, marks=None, shocks=(-.20,-.10,-.05,.05,.10,.20),
                          fee_rate=.001, transaction_cost_bps=5):
    """Deterministic mark-to-market shocks for current paper positions."""
    marks=marks or {}
    if not positions:
        return {"status":"no_open_positions","scenarios":[],"gross_exposure":0.0}
    cost=max(0.0,float(transaction_cost_bps))/10000
    fee=max(0.0,float(fee_rate))
    gross_exposure=0.0;scenarios=[]
    normalized=[]
    for p in positions:
        symbol=p.symbol if hasattr(p,"symbol") else p.get("symbol")
        entry=_num(p.entry if hasattr(p,"entry") else p.get("entry"))
        quantity=_num(p.quantity if hasattr(p,"quantity") else p.get("quantity"))
        side=p.side if hasattr(p,"side") else p.get("side")
        direction=1 if side=="long" else -1
        mark=_num(marks.get(symbol,entry),entry)
        entry_fee=_num(getattr(p,"entry_fee",p.get("entry_fee",0) if isinstance(p,dict) else 0))
        gross_exposure+=abs(mark*quantity)
        normalized.append((symbol,entry,quantity,direction,mark,entry_fee))
    for shock in shocks:
        pnl=0.0
        for symbol,entry,quantity,direction,mark,entry_fee in normalized:
            shocked=mark*(1+float(shock))
            exit_price=shocked*(1-cost if direction==1 else 1+cost)
            pnl+=(exit_price-entry)*quantity*direction-entry_fee-abs(exit_price*quantity)*fee
        scenarios.append({"shock_pct":round(float(shock)*100,2),"estimated_net_pnl":round(pnl,2),
                          "note":"Instant parallel price shock; ignores correlations, gaps, liquidity and forced liquidation."})
    return {"status":"indicative_stress_test","position_count":len(normalized),
            "gross_exposure":round(gross_exposure,2),"scenarios":scenarios,
            "warning":"Simplified deterministic sensitivity, not a VaR model or worst-case guarantee."}
