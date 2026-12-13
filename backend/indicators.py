import numpy as np
import pandas as pd

REQUIRED={"open","high","low","close","volume"}

def validate_ohlcv(frame, min_bars=60):
    if isinstance(min_bars, bool) or not isinstance(min_bars, int) or min_bars < 1:
        raise ValueError("min_bars must be a positive integer.")
    if frame is None or frame.empty: raise ValueError("No market candles returned.")
    missing=REQUIRED-set(frame.columns)
    if missing: raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")
    out=frame.copy()
    for col in REQUIRED: out[col]=pd.to_numeric(out[col],errors="coerce")
    out=out.dropna(subset=list(REQUIRED))
    out=out[(out.close>0)&(out.volume>=0)]
    out=out[(out.high>=out[["open","close","low"]].max(axis=1)) & (out.low<=out[["open","close","high"]].min(axis=1))]
    out=out[~out.index.duplicated(keep="last")].sort_index()
    if len(out)<min_bars: raise ValueError(f"At least {min_bars} valid candles are required.")
    return out

def ema(series,period):
    if period<2: raise ValueError("EMA period must be >=2.")
    return series.ewm(span=period,adjust=False,min_periods=period).mean()

def rsi(close,period=14):
    delta=close.diff()
    gain=delta.clip(lower=0).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    loss=(-delta.clip(upper=0)).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    rs=gain/loss.replace(0,np.nan)
    result=100-100/(1+rs)
    return result.where(loss.ne(0),100).where(gain.ne(0),0).fillna(50)

def atr(frame,period=14):
    prev=frame.close.shift(1)
    tr=pd.concat([(frame.high-frame.low),(frame.high-prev).abs(),(frame.low-prev).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/period,adjust=False,min_periods=period).mean()
