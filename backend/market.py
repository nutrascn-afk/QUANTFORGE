import os
import pandas as pd

class MarketData:
    """Read-only public market data with a secondary provider for USD crypto pairs."""
    def candles(self,symbol,market="crypto",timeframe="1h",limit=300):
        if not 60<=limit<=2000:raise ValueError("limit must be between 60 and 2000.")
        if market=="crypto":
            exchange_id=os.getenv("CRYPTO_EXCHANGE","kraken").lower()
            try:
                import ccxt
                exchange_type=getattr(ccxt,exchange_id,None)
                if exchange_type is None:raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
                ex=exchange_type({"enableRateLimit":True,"timeout":15000})
                rows=ex.fetch_ohlcv(symbol,timeframe=timeframe,limit=limit)
                if rows:
                    df=pd.DataFrame(rows,columns=["timestamp","open","high","low","close","volume"])
                    df["timestamp"]=pd.to_datetime(df.timestamp,unit="ms",utc=True)
                    return df.set_index("timestamp")
                raise ValueError("Crypto exchange returned no candles.")
            except Exception as primary_error:
                # Yahoo Finance is a secondary read-only source for USD-quoted crypto pairs only.
                if not symbol.endswith("/USD"):
                    raise RuntimeError(f"{exchange_id} market data unavailable: {primary_error}") from primary_error
                try:
                    import yfinance as yf
                    base=symbol.split("/")[0]
                    df=yf.Ticker(f"{base}-USD").history(period="60d",interval="60m",auto_adjust=False)
                    if df.empty:raise ValueError("Secondary Yahoo Finance feed returned no candles.")
                    df=df.rename(columns={c:str(c).lower().replace(" ","_") for c in df.columns})
                    df.index=pd.to_datetime(df.index,utc=True)
                    return df[["open","high","low","close","volume"]].tail(limit)
                except Exception as fallback_error:
                    raise RuntimeError(f"Both {exchange_id} and Yahoo Finance failed: {primary_error}; {fallback_error}") from fallback_error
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


    def order_book(self,symbol,market="crypto",limit=20):
        """Fetch a public read-only order-book snapshot; no account credentials are used."""
        if market!="crypto":
            raise ValueError("Order-book data is not available from the configured non-crypto provider.")
        exchange_id=os.getenv("CRYPTO_EXCHANGE","kraken").lower()
        import ccxt
        exchange_type=getattr(ccxt,exchange_id,None)
        if exchange_type is None:
            raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
        exchange=exchange_type({"enableRateLimit":True,"timeout":15000})
        if not exchange.has.get("fetchOrderBook"):
            raise ValueError(f"{exchange_id} does not expose public order-book data.")
        return exchange.fetch_order_book(symbol,limit=max(5,min(int(limit),50)))
