from dataclasses import dataclass
from .indicators import ema,rsi,atr,validate_ohlcv

@dataclass
class Signal:
    symbol:str
    side:str
    price:float
    stop:float
    target:float
    confidence:float
    strategy:str
    reason:str
    market:str="crypto"
    risk_multiplier:float=1.0

def generate_signal(frame,symbol,fast=20,slow=50):
    data=validate_ohlcv(frame)
    if fast<2 or fast>=slow: raise ValueError("fast EMA must be >=2 and lower than slow EMA.")
    ef,es=ema(data.close,fast),ema(data.close,slow)
    rv,av=rsi(data.close),atr(data)
    if any(__import__("pandas").isna(x) for x in [ef.iloc[-2],es.iloc[-2],ef.iloc[-1],es.iloc[-1],av.iloc[-1]]): return None
    price,vol=float(data.close.iloc[-1]),float(av.iloc[-1])
    if vol<=0:return None
    up=ef.iloc[-2]<=es.iloc[-2] and ef.iloc[-1]>es.iloc[-1]
    down=ef.iloc[-2]>=es.iloc[-2] and ef.iloc[-1]<es.iloc[-1]
    if up and 45<=rv.iloc[-1]<=72: side,reason="long","Bullish EMA crossover with RSI confirmation."
    elif down and 28<=rv.iloc[-1]<=55: side,reason="short","Bearish EMA crossover with RSI confirmation."
    else:return None
    dist=2*vol
    stop=price-dist if side=="long" else price+dist
    target=price+6*vol if side=="long" else price-6*vol
    confidence=min(.9,max(.5,.5+abs(float(ef.iloc[-1]-es.iloc[-1]))/price*8))
    return Signal(symbol,side,price,stop,target,confidence,"EMA_RSI_ATR",reason)
