import os
import time
from threading import RLock
from collections import OrderedDict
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
    """Read-only market data with bounded caching and provider telemetry."""
    CACHE_TTL_SECONDS = {"1m": 20, "5m": 60, "15m": 180, "30m": 300,
                         "1h": 600, "4h": 1800, "1d": 3600}
    # Render's 512 MiB instance must not retain an unbounded set of DataFrames.
    CACHE_MAX_ENTRIES = 48
    CACHE_MAX_BYTES = 16 * 1024 * 1024

    def __init__(self):
        self._cache = OrderedDict()
        self._cache_lock = RLock()
        self._stats = {"requests": 0, "cache_hits": 0, "provider_successes": 0,
            "provider_failures": 0, "last_success_at": None, "last_error_at": None,
            "last_error": None, "last_provider": None}

    def _record_success(self, provider):
        from datetime import datetime, timezone
        with self._cache_lock:
            self._stats["provider_successes"] += 1
            self._stats["last_success_at"] = datetime.now(timezone.utc).isoformat()
            self._stats["last_provider"] = provider
            self._stats["last_error"] = None

    def _record_failure(self, error):
        from datetime import datetime, timezone
        with self._cache_lock:
            self._stats["provider_failures"] += 1
            self._stats["last_error_at"] = datetime.now(timezone.utc).isoformat()
            self._stats["last_error"] = str(error)[:300]

    def _cache_size_bytes_locked(self):
        return sum(int(frame.memory_usage(index=True, deep=True).sum())
                   for _, frame in self._cache.values())

    def cache_status(self):
        with self._cache_lock:
            return {**self._stats, "cache_entries": len(self._cache),
                "cache_bytes": self._cache_size_bytes_locked(),
                "cache_max_bytes": self.CACHE_MAX_BYTES,
                "cache_max_entries": self.CACHE_MAX_ENTRIES,
                "cache_ttl_seconds": dict(self.CACHE_TTL_SECONDS),
                "policy": "Fresh cache only; expired candles are never served as current data."}

    def candles(self, symbol, market="crypto", timeframe="1h", limit=300):
        if not 60 <= limit <= 2000:
            raise ValueError("limit must be between 60 and 2000.")
        key = (str(symbol), str(market), str(timeframe), int(limit))
        now = time.monotonic()
        ttl = self.CACHE_TTL_SECONDS.get(timeframe, 60)
        with self._cache_lock:
            self._stats["requests"] += 1
            cached = self._cache.get(key)
            if cached and now - cached[0] <= ttl:
                self._cache.move_to_end(key)
                self._stats["cache_hits"] += 1
                result = cached[1].copy(deep=True)
                result.attrs.update(cached[1].attrs)
                result.attrs["cache_hit"] = True
                return result
            if cached:
                self._cache.pop(key, None)
        try:
            result = self._candles_uncached(symbol, market, timeframe, limit)
            result = result.copy(deep=True)
            result.attrs["cache_hit"] = False
            provider = result.attrs.get("provider", "unknown")
            with self._cache_lock:
                self._cache[key] = (time.monotonic(), result.copy(deep=True))
                self._cache.move_to_end(key)
                while self._cache and (
                    len(self._cache) > self.CACHE_MAX_ENTRIES
                    or self._cache_size_bytes_locked() > self.CACHE_MAX_BYTES
                ):
                    self._cache.popitem(last=False)
            self._record_success(provider)
            return result
        except Exception as exc:
            self._record_failure(exc)
            raise

    def _finalize(self, frame, timeframe, limit, resample_4h=False, provider="unknown", min_bars=60):
        frame = frame.copy()
        frame.index = pd.to_datetime(frame.index, utc=True)
        if resample_4h:
            frame = _resample_ohlcv(frame, timeframe)
        result = validate_ohlcv(frame, min_bars=min_bars).tail(limit)
        result.attrs["provider"] = provider
        return result

    @staticmethod
    def _twelve_data_key():
        return os.getenv("TWELVE_DATA_API_KEY", "").strip()

    def _twelve_data(self, symbol, timeframe, limit):
        from .twelvedata import fetch_candles
        frame = fetch_candles(symbol, timeframe, limit, self._twelve_data_key())
        return self._finalize(frame, timeframe, limit, provider="Twelve Data")

    def providers_status(self):
        exchange_id = os.getenv("CRYPTO_EXCHANGE", "kraken").lower()
        return {
            "crypto": {
                "primary": f"CCXT/{exchange_id}",
                "fallbacks": ["Yahoo Finance", "Twelve Data"],
                "twelve_data_configured": bool(self._twelve_data_key()),
                "execution": "read-only public market data",
            },
            "traditional_markets": {
                "primary": "Yahoo Finance",
                "fallback": "Twelve Data",
                "fallback_configured": bool(self._twelve_data_key()),
                "markets": ["stock", "etf", "forex", "commodity", "index"],
            },
            "order_book": {
                "provider": f"CCXT/{exchange_id}",
                "coverage": "supported crypto pairs only",
                "credentials_required": False,
            },
            "warning": "Provider availability, symbol coverage, delays and quotas vary. Entries are blocked when validated candles are stale.",
            "telemetry": self.cache_status(),
        }

    @staticmethod
    def _close_exchange(exchange):
        """Release CCXT's requests session after every short-lived public client."""
        close = getattr(exchange, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                # A cleanup failure must not mask the provider result/error.
                pass

    def _candles_uncached(self, symbol, market="crypto", timeframe="1h", limit=300):
        if not 60 <= limit <= 2000:
            raise ValueError("limit must be between 60 and 2000.")
        if market == "crypto":
            exchange_id = os.getenv("CRYPTO_EXCHANGE", "kraken").lower()
            primary_error = None
            try:
                import ccxt
                exchange_type = getattr(ccxt, exchange_id, None)
                if exchange_type is None:
                    raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
                ex = exchange_type({"enableRateLimit": True, "timeout": 15000})
                try:
                    rows = ex.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
                    if not rows:
                        raise ValueError("Crypto exchange returned no candles.")
                    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    df["timestamp"] = pd.to_datetime(df.timestamp, unit="ms", utc=True)
                    return self._finalize(df.set_index("timestamp"), timeframe, limit, provider=f"CCXT/{exchange_id}")
                finally:
                    self._close_exchange(ex)
            except Exception as exc:
                primary_error = exc
            yahoo_error = None
            if symbol.endswith("/USD"):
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
                        raise ValueError("Yahoo Finance returned no candles.")
                    df = df.rename(columns={col: str(col).lower().replace(" ", "_") for col in df.columns})
                    return self._finalize(df[["open", "high", "low", "close", "volume"]],
                                          timeframe, limit, resample_4h=True, provider="Yahoo Finance")
                except Exception as exc:
                    yahoo_error = exc
            if self._twelve_data_key():
                try:
                    return self._twelve_data(symbol, timeframe, limit)
                except Exception as fallback_error:
                    raise RuntimeError(
                        f"Crypto providers failed: CCXT ({primary_error}); Yahoo ({yahoo_error}); "
                        f"Twelve Data ({fallback_error})"
                    ) from fallback_error
            raise RuntimeError(
                f"CCXT/{exchange_id} failed: {primary_error}; Yahoo fallback: "
                f"{yahoo_error or 'not applicable'}; Twelve Data fallback is not configured."
            ) from primary_error

        if market in {"stock", "forex", "commodity", "index", "etf"}:
            primary_error = None
            try:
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
                return self._finalize(df[required], timeframe, limit, resample_4h=True,
                                      provider="Yahoo Finance")
            except Exception as exc:
                primary_error = exc
            if self._twelve_data_key():
                try:
                    fallback_symbol = symbol
                    if market == "forex" and symbol.endswith("=X") and len(symbol[:-2]) == 6:
                        pair = symbol[:-2]
                        fallback_symbol = f"{pair[:3]}/{pair[3:]}"
                    return self._twelve_data(fallback_symbol, timeframe, limit)
                except Exception as fallback_error:
                    raise RuntimeError(
                        f"Yahoo Finance failed for {symbol}: {primary_error}; "
                        f"Twelve Data fallback failed: {fallback_error}"
                    ) from fallback_error
            raise RuntimeError(
                f"Yahoo Finance failed for {symbol}: {primary_error}; "
                "Twelve Data fallback is not configured."
            ) from primary_error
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
        try:
            if not exchange.has.get("fetchOrderBook"):
                raise ValueError(f"{exchange_id} does not expose public order-book data.")
            return exchange.fetch_order_book(symbol, limit=max(5, min(int(limit), 50)))
        finally:
            self._close_exchange(exchange)

    def candles_since(self, symbol, market="crypto", timeframe="1m", since=None,
                      until=None, max_bars=20000):
        """Fetch bounded historical candles from a timestamp, paginating CCXT where supported.

        Traditional-market providers expose only their provider-limited recent window;
        callers must verify the returned coverage and fail closed on gaps.
        """
        if since is None:
            raise ValueError("since is required for historical candle retrieval.")
        if isinstance(max_bars, bool) or not isinstance(max_bars, int) or not 60 <= max_bars <= 50000:
            raise ValueError("max_bars must be between 60 and 50000.")
        start = pd.Timestamp(since)
        start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
        end = pd.Timestamp.now(tz="UTC") if until is None else pd.Timestamp(until)
        end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
        if end < start:
            raise ValueError("until must not precede since.")
        if market != "crypto":
            frame = self.candles(symbol, market, timeframe, 2000)
            return frame.loc[(frame.index >= start) & (frame.index <= end)].copy()

        exchange_id = os.getenv("CRYPTO_EXCHANGE", "kraken").lower()
        import ccxt
        exchange_type = getattr(ccxt, exchange_id, None)
        if exchange_type is None:
            raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
        exchange = exchange_type({"enableRateLimit": True, "timeout": 15000})
        try:
            if not exchange.has.get("fetchOHLCV"):
                raise ValueError(f"{exchange_id} does not expose historical OHLCV pagination.")
            step_ms = int(exchange.parse_timeframe(timeframe) * 1000)
            cursor = int(start.timestamp() * 1000)
            end_ms = int(end.timestamp() * 1000)
            page_size = min(1000, max_bars)
            rows = {}
            while cursor <= end_ms and len(rows) < max_bars:
                request_limit = min(page_size, max_bars-len(rows))
                page = exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=cursor, limit=request_limit)
                if not page:
                    break
                previous_cursor = cursor
                valid_page = [row for row in page if row and len(row) >= 6]
                for row in valid_page:
                    stamp = int(row[0])
                    if cursor <= stamp <= end_ms:
                        rows[stamp] = row[:6]
                last_stamp = max((int(row[0]) for row in valid_page), default=None)
                if last_stamp is None:
                    break
                cursor = last_stamp + step_ms
                # Some exchanges impose a lower hard page size than requested.
                # A short non-empty page is not proof of end-of-history; ask again
                # from the next timestamp and stop only on an empty/non-advancing page.
                if cursor <= previous_cursor:
                    break
            if not rows:
                return pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                                    index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))
            frame = pd.DataFrame(list(rows.values()),
                                 columns=["timestamp", "open", "high", "low", "close", "volume"])
            frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True)
            frame = frame.sort_values("timestamp").set_index("timestamp")
            return self._finalize(frame, timeframe, max_bars, provider=f"CCXT/{exchange_id}", min_bars=1)
        finally:
            self._close_exchange(exchange)
