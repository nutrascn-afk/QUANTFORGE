import pandas as pd
from .indicators import validate_ohlcv,ema,rsi,atr

def run_backtest(frame,initial_balance=10000,fee_rate=.001,spread_bps=2,slippage_bps=3,risk_fraction=.005):
    data=validate_ohlcv(frame); close=data.close
    fast,slow=ema(close,20),ema(close,50); mom,vol= rsi(close),atr(data)
    cash=float(initial_balance); qty=0.; entry=stop=target=0.; entry_fee=0.; equity=[]; trades=[]
    cost=(spread_bps+slippage_bps)/10000
    for i in range(2,len(data)):
        px=float(close.iloc[i]); prev=i-1
        if qty==0 and pd.notna(fast.iloc[prev]) and pd.notna(slow.iloc[prev]) and pd.notna(vol.iloc[prev]):
            crossed=fast.iloc[prev]>slow.iloc[prev] and fast.iloc[prev-1]<=slow.iloc[prev-1]
            if crossed and 45<=mom.iloc[prev]<=72:
                entry=px*(1+cost); stop=entry-2*float(vol.iloc[prev]); target=entry+6*float(vol.iloc[prev])
                q=min(cash*risk_fraction/max(entry-stop,1e-12),cash*.25/entry); fee=q*entry*fee_rate
                if q>0 and q*entry+fee<=cash:cash-=q*entry+fee;qty=q;entry_fee=fee
        elif qty>0 and (px<=stop or px>=target):
            exit_px=px*(1-cost); fee=qty*exit_px*fee_rate; pnl=qty*(exit_px-entry)-entry_fee-fee
            cash+=qty*exit_px-fee; trades.append({"entry":entry,"exit":exit_px,"quantity":qty,"pnl":pnl,"fees":entry_fee+fee});qty=0;entry_fee=0
        equity.append(cash+qty*px)
    final=cash+qty*float(close.iloc[-1]); curve=pd.Series(equity,dtype=float)
    dd=float(((curve.cummax()-curve)/curve.cummax()).max()) if len(curve) else 0
    wins=sum(t["pnl"]>0 for t in trades)
    return {"initial_balance":initial_balance,"final_equity":round(final,2),"return_pct":round((final/initial_balance-1)*100,2),
        "trades":len(trades),"win_rate":round(wins/len(trades),4) if trades else 0,"max_drawdown":round(dd,4),
        "equity_curve":[round(float(x),2) for x in equity],"trade_log":trades,
        "note":"Historical simulation with estimated costs; not predictive and not a promise of future performance."}
