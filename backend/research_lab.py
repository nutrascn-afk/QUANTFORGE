"""Research-only model validation, walk-forward and Monte Carlo utilities."""
from __future__ import annotations
import math
import numpy as np
import pandas as pd
from .indicators import validate_ohlcv
from .backtest import run_backtest


def monte_carlo_trade_paths(trades,initial_balance=10000.0,simulations=1000,horizon=None,seed=17):
    pnls=np.asarray([float(t.get("pnl",0)) for t in (trades or []) if isinstance(t,dict)],dtype=float)
    pnls=pnls[np.isfinite(pnls)]
    if len(pnls)<10:
        return {"status":"insufficient_data","trade_count":int(len(pnls)),"required_trades":10}
    simulations=max(100,min(int(simulations),5000));horizon=max(10,min(int(horizon or len(pnls)),500))
    rng=np.random.default_rng(seed)
    sampled=rng.choice(pnls,size=(simulations,horizon),replace=True)
    equity=float(initial_balance)+np.cumsum(sampled,axis=1)
    peaks=np.maximum.accumulate(np.column_stack([np.full(simulations,float(initial_balance)),equity]),axis=1)
    dd=(peaks[:,1:]-equity)/np.maximum(peaks[:,1:],1e-12)
    final=equity[:,-1];max_dd=np.max(dd,axis=1)
    return {"status":"complete","simulations":simulations,"horizon_trades":horizon,"source_trades":int(len(pnls)),
        "final_equity_percentiles":{str(q):round(float(np.percentile(final,q)),2) for q in (5,25,50,75,95)},
        "max_drawdown_percentiles":{str(q):round(float(np.percentile(max_dd,q)),4) for q in (50,90,95)},
        "probability_of_capital_depletion":round(float(np.mean(np.min(equity,axis=1)<=0)),4),
        "method":"Bootstrap with replacement from historical paper-trade P/L; path order and future distribution may differ.",
        "warning":"Scenario analysis only. It is not a forecast or guarantee."}


def walk_forward_validation(frame,initial_balance=10000.0,fee_rate=.001,spread_bps=2,slippage_bps=3,risk_fraction=.005,folds=3):
    data=validate_ohlcv(frame);folds=max(2,min(int(folds),5))
    warmup=max(120,60)
    test_size=(len(data)-warmup)//folds
    if test_size<30:
        return {"status":"insufficient_data","bars":len(data),"required_bars":warmup+folds*30}
    output=[]
    for index in range(folds):
        start=warmup+index*test_size
        end=len(data) if index==folds-1 else min(len(data),start+test_size)
        if end-start<30:continue
        result=run_backtest(data.iloc[:end],initial_balance,fee_rate,spread_bps,slippage_bps,risk_fraction,start_index=start)
        output.append({"fold":index+1,"train_bars":start,"test_bars":end-start,
            "return_pct":result["return_pct"],"trades":result["trades"],"win_rate":result["win_rate"],
            "max_drawdown":result["max_drawdown"],"final_equity":result["final_equity"]})
    if not output:return {"status":"insufficient_data","bars":len(data)}
    returns=[x["return_pct"] for x in output]
    return {"status":"complete","folds":output,"mean_return_pct":round(float(np.mean(returns)),3),
        "median_return_pct":round(float(np.median(returns)),3),"positive_folds":sum(v>0 for v in returns),
        "note":"Expanding-window chronological out-of-sample evaluation of the existing baseline strategy. No parameter tuning or future data leakage."}


def train_direction_baseline(frame,train_fraction=.7,iterations=500):
    data=validate_ohlcv(frame)
    close=pd.to_numeric(data.close,errors="coerce")
    volume=pd.to_numeric(data.volume,errors="coerce")
    returns=close.pct_change()
    features=pd.DataFrame({
        "return_1":returns,
        "return_3":close.pct_change(3),
        "return_10":close.pct_change(10),
        "volatility_10":returns.rolling(10).std(),
        "volume_ratio":volume/volume.rolling(20).median().replace(0,np.nan),
        "range_pct":(pd.to_numeric(data.high)-pd.to_numeric(data.low))/close,
    },index=data.index)
    future=close.shift(-1)
    target=(future>close).astype(float).where(future.notna())
    dataset=features.join(target.rename("target")).replace([np.inf,-np.inf],np.nan).dropna()
    if len(dataset)<120:return {"status":"insufficient_data","samples":len(dataset),"required_samples":120}
    split=int(len(dataset)*train_fraction)
    if split<80 or len(dataset)-split<30:return {"status":"insufficient_data","samples":len(dataset)}
    x_train=dataset.iloc[:split,:-1].to_numpy(dtype=float);y_train=dataset.iloc[:split,-1].to_numpy(dtype=float)
    x_test=dataset.iloc[split:,:-1].to_numpy(dtype=float);y_test=dataset.iloc[split:,-1].to_numpy(dtype=float)
    mean=x_train.mean(axis=0);scale=x_train.std(axis=0);scale=np.where(scale<1e-10,1.0,scale)
    x_train=(x_train-mean)/scale;x_test=(x_test-mean)/scale
    if len(np.unique(y_train))<2:return {"status":"insufficient_class_balance","samples":len(dataset)}
    weights=np.zeros(x_train.shape[1]);bias=0.0;rate=.08
    for _ in range(max(100,min(int(iterations),2000))):
        logits=np.clip(x_train@weights+bias,-30,30);prob=1/(1+np.exp(-logits))
        error=prob-y_train
        weights-=rate*((x_train.T@error)/len(y_train)+.01*weights)
        bias-=rate*float(error.mean())
    probabilities=1/(1+np.exp(-np.clip(x_test@weights+bias,-30,30)))
    predictions=(probabilities>=.5).astype(float)
    accuracy=float((predictions==y_test).mean())
    pos=y_test==1;neg=y_test==0
    recall_pos=float((predictions[pos]==1).mean()) if pos.any() else 0
    recall_neg=float((predictions[neg]==0).mean()) if neg.any() else 0
    baseline=max(float(y_test.mean()),1-float(y_test.mean()))
    return {"status":"research_only","train_samples":len(y_train),"test_samples":len(y_test),
        "accuracy":round(accuracy,4),"majority_baseline_accuracy":round(baseline,4),
        "balanced_accuracy":round((recall_pos+recall_neg)/2,4),
        "brier_score":round(float(np.mean((probabilities-y_test)**2)),4),
        "test_positive_rate":round(float(y_test.mean()),4),
        "standardized_coefficients":{name:round(float(value),5) for name,value in zip(features.columns,weights)},
        "note":"Chronological logistic-regression baseline. No live signals, no automated execution, and no claim of predictive edge."}


def stress_test_positions(positions,shocks=(-.20,-.10,-.05,.05,.10,.20)):
    scenarios=[]
    for shock in shocks:
        pnl=0.0
        for position in (positions or []):
            side=position.get("side")
            entry=float(position.get("entry",0));qty=float(position.get("quantity",0))
            if entry<=0 or qty<=0 or side not in {"long","short"}:continue
            move=entry*float(shock)
            pnl+=move*qty*(1 if side=="long" else -1)
        scenarios.append({"underlying_shock_pct":round(float(shock)*100,2),"estimated_pnl":round(pnl,2)})
    return {"status":"scenario_only","scenarios":scenarios,
        "note":"Parallel price shocks against entry notional; excludes correlations, gaps, liquidity, margin calls and changing volatility."}


def portfolio_risk_metrics(frames):
    returns={}
    for symbol,frame in (frames or {}).items():
        close=pd.to_numeric(frame["close"],errors="coerce").dropna()
        if len(close)>=31:returns[symbol]=close.pct_change().dropna().tail(100)
    if len(returns)<2:return {"status":"insufficient_data","assets":len(returns)}
    aligned=pd.concat({k:v.rename(k) for k,v in returns.items()},axis=1,join="inner").dropna()
    if len(aligned)<30:return {"status":"insufficient_aligned_data","aligned_observations":len(aligned)}
    portfolio=aligned.mean(axis=1)
    var=float(portfolio.quantile(.05));tail=portfolio[portfolio<=var]
    return {"status":"complete","assets":list(aligned.columns),"observations":len(aligned),
        "equal_weight_return_per_bar_pct":round(float(portfolio.mean())*100,5),
        "equal_weight_volatility_per_bar_pct":round(float(portfolio.std(ddof=1))*100,5),
        "historical_var_95_per_bar_pct":round(var*100,5),
        "historical_cvar_95_per_bar_pct":round(float(tail.mean())*100,5) if len(tail) else None,
        "correlation":{a:{b:round(float(aligned[a].corr(aligned[b])),3) for b in aligned.columns} for a in aligned.columns},
        "note":"Equal-weight historical return proxy; not annualized and not a forecast of portfolio loss."}
