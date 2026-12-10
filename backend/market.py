import pandas as pd

class MarketData:
    """Read-only public market data. Provider errors are surfaced, never fabricated."""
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
            interval="60m" if timeframe=="1h" else timeframe
            period="7d" if interval=="1m" else ("60d" if interval in {"2m","5m","15m","30m","60m","90m"} else "max")
            df=yf.Ticker(symbol).history(period=period,interval=interval,auto_adjust=False)
            if df.empty:raise ValueError(f"Yahoo Finance returned no candles for {symbol}.")
            df=df.rename(columns={c:str(c).lower().replace(" ","_") for c in df.columns})
            df.index=pd.to_datetime(df.index,utc=True)
            required=["open","high","low","close","volume"]
            if not set(required).issubset(df.columns):raise ValueError("Yahoo Finance response is missing OHLCV columns.")
            return df[required].tail(limit)
        raise ValueError("market must be crypto, stock, forex, commodity, index, or etf.")
