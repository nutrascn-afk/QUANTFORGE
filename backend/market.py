import pandas as pd

class MarketData:
    """Read-only market data. Provider errors are surfaced, never replaced with fabricated prices."""
    def candles(self,symbol,market="crypto",timeframe="1h",limit=300):
        if not 60<=limit<=2000:raise ValueError("limit must be between 60 and 2000.")
        if market=="crypto":
            import ccxt
            ex=ccxt.binance({"enableRateLimit":True,"timeout":15000})
            rows=ex.fetch_ohlcv(symbol,timeframe=timeframe,limit=limit)
            if not rows:raise ValueError("Crypto provider returned no candles.")
            df=pd.DataFrame(rows,columns=["timestamp","open","high","low","close","volume"])
            df["timestamp"]=pd.to_datetime(df.timestamp,unit="ms",utc=True)
            return df.set_index("timestamp")
        if market in {"stock","forex","commodity","index","etf"}:
            import yfinance as yf
            period="max" if timeframe in {"1d","1wk","1mo"} else "730d"
            interval=timeframe if timeframe in {"1m","2m","5m","15m","30m","60m","90m","1h","1d","5d","1wk","1mo"} else "1h"
            df=yf.Ticker(symbol).history(period=period,interval=interval,auto_adjust=False)
            if df.empty:raise ValueError(f"Yahoo Finance returned no candles for {symbol}.")
            df=df.rename(columns={c:str(c).lower().replace(" ","_") for c in df.columns})
            df.index=pd.to_datetime(df.index,utc=True)
            return df[["open","high","low","close","volume"]].tail(limit)
        raise ValueError("market must be crypto, stock, forex, commodity, index, or etf.")
