import os
import pandas as pd
from .indicators import validate_ohlcv


def _resample_ohlcv(frame, timeframe):
    """Resample provider hourly candles into a valid 4-hour OHLCV series."""
    if timeframe != "4h":
        return frame
    return frame.resample("4h", label="right", closed="right").agg({
        "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum",
    }).dropna(subset=["open", "high", "low", "close"])


def _yahoo_interval(timeframe):
    return {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
            "1h": "60m", "4h": "60m", "1d": "1d"}.get(timeframe)


class MarketData:
    """Read-only public market data with validated OHLCV and provider fallback."""
    def _finalize(self, frame, timeframe, limit, resample_4h=False):
        frame = frame.copy()
        frame.index = pd.to_datetime(frame.index, utc=True)
        if resample_4h:
            frame = _resample_ohlcv(frame, timeframe)
        return validate_ohlcv(frame).tail(limit)

    def candles(self, symbol, market="crypto", timeframe="1h", limit=300):
        if not 60 <= limit <= 2000:
            raise ValueError("limit must be between 60 and 2000.")
        if market == "crypto":
            exchange_id = os.getenv("CRYPTO_EXCHANGE", "kraken").lower()
            try:
                import ccxt
                exchange_type = getattr(ccxt, exchange_id, None)
                if exchange_type is None:
                    raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
                ex = exchange_type({"enableRateLimit": True, "timeout": 15000})
                rows = ex.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
                if rows:
                    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    df["timestamp"] = pd.to_datetime(df.timestamp, unit="ms", utc=True)
                    return self._finalize(df.set_index("timestamp"), timeframe, limit)
                raise ValueError("Crypto exchange returned no candles.")
            except Exception as primary_error:
                if not symbol.endswith("/USD"):
                    raise RuntimeError(f"{exchange_id} market data unavailable: {primary_error}") from primary_error
                try:
                    import yfinance as yf
                    interval = _yahoo_interval(timeframe)
                    if interval is None:
                        raise ValueError(f"Yahoo fallback does not support timeframe {timeframe}.")
                    base = symbol.split("/")[0]
                    period = "7d" if interval == "1m" else (
                        "60d" if interval in {"5m", "15m", "30m", "60m"} else "max")
                    df = yf.Ticker(f"{base}-USD").history(period=period, interval=interval, auto_adjust=False)
                    if df.empty:
                        raise ValueError("Secondary Yahoo Finance feed returned no candles.")
                    df = df.rename(columns={col: str(col).lower().replace(" ", "_") for col in df.columns})
                    return self._finalize(df[["open", "high", "low", "close", "volume"]], timeframe, limit, resample_4h=True)
                except Exception as fallback_error:
                    raise RuntimeError(
                        f"Both {exchange_id} and Yahoo Finance failed: {primary_error}; {fallback_error}"
                    ) from fallback_error
        if market in {"stock", "forex", "commodity", "index", "etf"}:
            import yfinance as yf
            interval = _yahoo_interval(timeframe)
            if interval is None:
                raise ValueError(f"Yahoo Finance does not support timeframe {timeframe}.")
            period = "7d" if interval == "1m" else (
                "60d" if interval in {"5m", "15m", "30m", "60m"} else "max")
            df = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False)
            if df.empty:
                raise ValueError(f"Yahoo Finance returned no candles for {symbol}.")
            df = df.rename(columns={col: str(col).lower().replace(" ", "_") for col in df.columns})
            required = ["open", "high", "low", "close", "volume"]
            if not set(required).issubset(df.columns):
                raise ValueError("Yahoo Finance response is missing OHLCV columns.")
            return self._finalize(df[required], timeframe, limit, resample_4h=True)
        raise ValueError("market must be crypto, stock, forex, commodity, index, or etf.")

    def order_book(self, symbol, market="crypto", limit=20):
        """Fetch a public read-only order-book snapshot; no account credentials are used."""
        if market != "crypto":
            raise ValueError("Order-book data is not available from the configured non-crypto provider.")
        exchange_id = os.getenv("CRYPTO_EXCHANGE", "kraken").lower()
        import ccxt
        exchange_type = getattr(ccxt, exchange_id, None)
        if exchange_type is None:
            raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
        exchange = exchange_type({"enableRateLimit": True, "timeout": 15000})
        if not exchange.has.get("fetchOrderBook"):
            raise ValueError(f"{exchange_id} does not expose public order-book data.")
        return exchange.fetch_order_book(symbol, limit=max(5, min(int(limit), 50)))
