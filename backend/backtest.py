import pandas as pd
from .indicators import validate_ohlcv,ema,rsi,atr

def run_backtest(frame,initial_balance=10000,fee_rate=.001,spread_bps=2,slippage_bps=3,risk_fraction=.005,
                 fast_period=20,slow_period=50,rsi_long_min=45,rsi_long_max=72,
                 rsi_short_min=28,rsi_short_max=55,stop_atr=2.0,reward_r=3.0,start_index=60):
    data=validate_ohlcv(frame); close=data.close
    fast,slow=ema(close,int(fast_period)),ema(close,int(slow_period))
    mom,vol=rsi(close),atr(data)
    cash=float(initial_balance); qty=0.; side=None; entry=stop=target=0.; entry_fee=0.; equity=[]; trades=[]
    cost=(spread_bps+slippage_bps)/10000
    for i in range(2,len(data)):
        px=float(close.iloc[i]); prev=i-1
        if qty==0 and i>=max(2,int(start_index)) and pd.notna(fast.iloc[prev]) and pd.notna(slow.iloc[prev]) and pd.notna(vol.iloc[prev]):
            up=fast.iloc[prev]>slow.iloc[prev] and fast.iloc[prev-1]<=slow.iloc[prev-1]
            down=fast.iloc[prev]<slow.iloc[prev] and fast.iloc[prev-1]>=slow.iloc[prev-1]
            direction="long" if up and rsi_long_min<=mom.iloc[prev]<=rsi_long_max else ("short" if down and rsi_short_min<=mom.iloc[prev]<=rsi_short_max else None)
            if direction:
                entry=px*(1+cost if direction=="long" else 1-cost)
                distance=stop_atr*float(vol.iloc[prev]); stop=entry-distance if direction=="long" else entry+distance
                target=entry+reward_r*distance if direction=="long" else entry-reward_r*distance
                q=min(cash*risk_fraction/max(distance,1e-12),cash*.25/entry); fee=q*entry*fee_rate
                if q>0 and q*entry+fee<=cash:
                    cash-=q*entry+fee;qty=q;entry_fee=fee;side=direction;entry_time=str(data.index[i])
        elif qty>0:
            hit_stop=px<=stop if side=="long" else px>=stop
            hit_target=px>=target if side=="long" else px<=target
            if hit_stop or hit_target:
                exit_px=px*(1-cost if side=="long" else 1+cost)
                fee=qty*exit_px*fee_rate
                pnl=qty*(exit_px-entry)*(1 if side=="long" else -1)-entry_fee-fee
                cash+=qty*(exit_px if side=="long" else 2*entry-exit_px)-fee
                trades.append({"side":side,"entry":entry,"exit":exit_px,"quantity":qty,"pnl":pnl,"fees":entry_fee+fee,"entry_time":entry_time,"exit_time":str(data.index[i])})
                qty=0;entry_fee=0;side=None
        mark=float(close.iloc[i])
        equity.append(cash+(qty*mark if side=="long" else qty*(2*entry-mark) if side=="short" else 0))
    final=cash+(qty*float(close.iloc[-1]) if side=="long" else qty*(2*entry-float(close.iloc[-1])) if side=="short" else 0)
    curve=pd.Series(equity,dtype=float)
    dd=float(((curve.cummax()-curve)/curve.cummax()).max()) if len(curve) else 0
    wins=sum(t["pnl"]>0 for t in trades)
    return {"initial_balance":initial_balance,"final_equity":round(final,2),"return_pct":round((final/initial_balance-1)*100,2),
        "trades":len(trades),"win_rate":round(wins/len(trades),4) if trades else 0,"max_drawdown":round(dd,4),
        "equity_curve":[round(float(x),2) for x in equity],"trade_log":trades,
        "parameters":{"fast_period":fast_period,"slow_period":slow_period,"rsi_long_min":rsi_long_min,"rsi_long_max":rsi_long_max,
            "rsi_short_min":rsi_short_min,"rsi_short_max":rsi_short_max,"stop_atr":stop_atr,"reward_r":reward_r},
        "note":"Historical simulation with estimated costs; not predictive and not a promise of future performance."}
