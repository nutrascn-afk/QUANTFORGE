import pandas as pd
from .indicators import validate_ohlcv,ema,rsi,atr
from .strategy import Signal

def trend_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<60:return None
    fast,slow=ema(data.close,20),ema(data.close,50);mom,vol=rsi(data.close),atr(data)
    if pd.isna(fast.iloc[-2]) or pd.isna(vol.iloc[-1]):return None
    up=fast.iloc[-2]<=slow.iloc[-2] and fast.iloc[-1]>slow.iloc[-1]
    down=fast.iloc[-2]>=slow.iloc[-2] and fast.iloc[-1]<slow.iloc[-1]
    if up and 45<=mom.iloc[-1]<=72:side,reason="long","EMA 20/50 bullish crossover with RSI confirmation."
    elif down and 28<=mom.iloc[-1]<=55:side,reason="short","EMA 20/50 bearish crossover with RSI confirmation."
    else:return None
    px=float(data.close.iloc[-1]);d=2*float(vol.iloc[-1])
    return Signal(symbol,side,px,px-d if side=="long" else px+d,px+3*d if side=="long" else px-3*d,.65,"TREND_EMA_RSI",reason)

def breakout_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<30:return None
    prior=data.iloc[-21:-1];last=data.iloc[-1];vol=float(atr(data).iloc[-1])
    if vol<=0:return None
    upper=float(prior.high.max());lower=float(prior.low.min());px=float(last.close)
    avg=float(data.volume.iloc[-21:-1].mean());volume_ok=avg<=0 or float(last.volume)>=1.1*avg
    if px>upper and volume_ok:side,reason="long","20-candle high breakout with volume confirmation."
    elif px<lower and volume_ok:side,reason="short","20-candle low breakdown with volume confirmation."
    else:return None
    d=2*vol
    return Signal(symbol,side,px,px-d if side=="long" else px+d,px+3*d if side=="long" else px-3*d,.7,"DONCHIAN_BREAKOUT",reason)

def mean_reversion_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<30:return None
    mid=data.close.rolling(20).mean();std=data.close.rolling(20).std()
    lower,upper=mid-2*std,mid+2*std;mom=rsi(data.close);vol=float(atr(data).iloc[-1])
    px=float(data.close.iloc[-1]);center=float(mid.iloc[-1])
    if vol<=0 or pd.isna(lower.iloc[-1]):return None
    if px<lower.iloc[-1] and mom.iloc[-1]<30 and center>px:side,stop,target="long",px-1.5*vol,center
    elif px>upper.iloc[-1] and mom.iloc[-1]>70 and center<px:side,stop,target="short",px+1.5*vol,center
    else:return None
    return Signal(symbol,side,px,stop,target,.6,"MEAN_REVERSION_BB_RSI","Bollinger extension with RSI extreme; target is the middle band.")

def momentum_signal(frame,symbol,lookback=20,threshold=0.025):
    """Cost-aware paper candidate for persistent directional momentum."""
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<max(60,lookback+2):return None
    fast,slow=ema(data.close,20),ema(data.close,50)
    mom=rsi(data.close);vol=atr(data)
    px=float(data.close.iloc[-1]);reference=float(data.close.iloc[-lookback-1])
    if reference<=0 or pd.isna(fast.iloc[-1]) or pd.isna(slow.iloc[-1]) or pd.isna(mom.iloc[-1]):
        return None
    change=px/reference-1
    distance=float(vol.iloc[-1])
    if distance<=0:return None
    if px>float(fast.iloc[-1])>float(slow.iloc[-1]) and change>=threshold and mom.iloc[-1]>=50:
        side="long"
    elif px<float(fast.iloc[-1])<float(slow.iloc[-1]) and change<=-threshold and mom.iloc[-1]<=50:
        side="short"
    else:
        return None
    stop_distance=2*distance
    return Signal(symbol,side,px,
        px-stop_distance if side=="long" else px+stop_distance,
        px+3*stop_distance if side=="long" else px-3*stop_distance,
        .62,"MOMENTUM_ROC_EMA",
        f"{lookback}-bar momentum {change:.2%} with EMA20/50 alignment and RSI confirmation.")


def generate_all_signals(frame,symbol):
    signals=[trend_signal(frame,symbol),breakout_signal(frame,symbol),mean_reversion_signal(frame,symbol),momentum_signal(frame,symbol)]
    return [s for s in signals if s is not None]


def route_signals(signals, regime="unknown", volatility_regime="stable"):
    """Choose strategies suited to the detected regime; never manufacture a signal."""
    if not signals:
        return []
    if regime=="sideways":
        preferred=[s for s in signals if s.strategy=="MEAN_REVERSION_BB_RSI"]
    elif regime=="bullish":
        preferred=[s for s in signals if s.side=="long" and s.strategy in {"TREND_EMA_RSI","DONCHIAN_BREAKOUT","MOMENTUM_ROC_EMA"}]
    elif regime=="bearish":
        preferred=[s for s in signals if s.side=="short" and s.strategy in {"TREND_EMA_RSI","DONCHIAN_BREAKOUT"}]
    else:
        preferred=list(signals)
    if volatility_regime=="expanding":
        breakout=[s for s in preferred if s.strategy=="DONCHIAN_BREAKOUT"]
        if breakout:
            preferred=breakout
    return preferred
