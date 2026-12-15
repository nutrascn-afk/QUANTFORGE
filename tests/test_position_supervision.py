import numpy as np
import pandas as pd

from backend.paper import PaperBroker
from backend.strategy import Signal


def market_frame(end, price=106.0):
    end = pd.Timestamp(end).floor("min")
    index = pd.date_range(end=end, periods=100, freq="min", tz="UTC")
    close = pd.Series(np.linspace(100.0, price, len(index)), index=index)
    return pd.DataFrame({
        "open": close, "high": close + 1.0, "low": close - 1.0,
        "close": close, "volume": 1000.0,
    }, index=index)


def configured_broker():
    broker = PaperBroker(balance=10000, fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("BTC/USD", "long", 100, 90, 105, .7, "test", "test position")
    assert broker.open(signal)["opened"]
    from datetime import datetime, timezone, timedelta
    broker.positions["BTC/USD"].opened_at = (datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat()
    return broker


def test_fresh_one_minute_bar_closes_target_without_waiting_for_full_market_scan(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc))
    broker.positions["BTC/USD"].opened_at = frame.index[-5].isoformat()
    events = []
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.store, "log", lambda kind, payload: events.append((kind, payload)))
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)
    monkeypatch.setattr(main, "notify", lambda message: {"sent": False})

    result = main.supervise_open_positions_once()

    assert result["checked"] == 1
    assert result["stale_data"] == 0
    assert result["closed"] == 1
    assert not broker.positions
    assert any(kind == "trade" for kind, _ in events)


def test_stale_one_minute_data_never_marks_or_closes_positions(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone, timedelta

    broker = configured_broker()
    monkeypatch.setattr(main, "broker", broker)
    stale_frame = market_frame(datetime.now(timezone.utc)-timedelta(days=2))
    monkeypatch.setattr(main.market_data, "candles", lambda *args: stale_frame)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: stale_frame)
    monkeypatch.setattr(main.store, "log", lambda *args: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)

    result = main.supervise_open_positions_once()

    assert result["stale_data"] == 1
    assert result["checked"] == 0
    assert result["closed"] == 0
    assert "BTC/USD" in broker.positions


def test_adverse_mark_change_is_persisted_without_new_best_price(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = PaperBroker(balance=10000, fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("BTC/USD", "long", 100, 90, 130, .7, "test", "persistence test")
    assert broker.open(signal)["opened"]
    frame = market_frame(datetime.now(timezone.utc), price=106.0)
    broker.positions["BTC/USD"].opened_at = frame.index[-5].isoformat()
    broker.positions["BTC/USD"].best_price = 110.0
    broker.marks["BTC/USD"] = 107.0
    persisted = []

    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.store, "log", lambda *args: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: persisted.append(broker.export_state()) or True)
    monkeypatch.setattr(main, "notify", lambda message: {"sent": False})

    result = main.supervise_open_positions_once()

    assert result["checked"] >= 1
    assert result["closed"] == 0
    assert broker.positions["BTC/USD"].best_price == 110.0
    assert broker.marks["BTC/USD"] < 107.0
    assert len(persisted) == 1


def test_supervisor_processes_all_pending_minute_bars_in_order(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc), price=101.0)
    broker.positions["BTC/USD"].opened_at = frame.index[-5].isoformat()
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main, "store", type("Store", (), {"log": lambda *args: None})())
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)
    monkeypatch.setattr(main, "notify", lambda *args: {"sent": False})

    result = main.supervise_open_positions_once()

    assert result["processed_bars"] >= 2
    assert result["exit_timeframe"] == "1m"
    assert result["trailing_atr_timeframe"] == "1h"
    assert broker.positions["BTC/USD"].last_processed_bar == frame.iloc[:-1].index[-1].isoformat()


def test_supervisor_does_not_skip_unavailable_minute_history(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone, timedelta

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc), price=101.0)
    broker.positions["BTC/USD"].opened_at = (datetime.now(timezone.utc)-timedelta(hours=5)).isoformat()
    broker.positions["BTC/USD"].last_processed_bar = broker.positions["BTC/USD"].opened_at
    events = []
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.store, "log", lambda kind, payload: events.append((kind, payload)))
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)

    result = main.supervise_open_positions_once()

    assert result["history_gaps"] == 1
    assert result["processed_bars"] == 0
    assert "BTC/USD" in broker.positions
    assert any(kind == "position_supervision_history_gap" for kind, _ in events)

def test_crypto_supervisor_fails_closed_on_internal_minute_gap(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc), price=101.0)
    last_processed = frame.index[-8].isoformat()
    broker.positions["BTC/USD"].opened_at = last_processed
    broker.positions["BTC/USD"].last_processed_bar = last_processed
    frame = frame.drop(frame.index[-4])
    events = []
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.store, "log", lambda kind, payload: events.append((kind, payload)))
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)

    result = main.supervise_open_positions_once()

    assert result["history_gaps"] == 1
    assert result["processed_bars"] == 0
    assert broker.positions["BTC/USD"].last_processed_bar == last_processed
    assert any(kind == "position_supervision_history_gap" for kind, _ in events)

def test_minute_history_paginates_until_provider_has_no_newer_bars(monkeypatch):
    import backend.main as main

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    first = market_frame(start + pd.Timedelta(minutes=2)).iloc[-3:-1]
    second = market_frame(start + pd.Timedelta(minutes=4)).iloc[-3:-1]
    calls = []

    def fetch(symbol, market, timeframe, *, since, until, max_bars):
        assert timeframe == "1m"
        assert max_bars == 50000
        calls.append(pd.Timestamp(since))
        if len(calls) == 1:
            return first
        if len(calls) == 2:
            return second
        return first.iloc[0:0]

    monkeypatch.setattr(main.market_data, "candles_since", fetch)
    result = main._fetch_complete_minute_history(
        "BTC/USD", "crypto", start, start + pd.Timedelta(minutes=5)
    )

    assert len(calls) == 3
    assert len(result) == 4
    assert result.index.is_monotonic_increasing
    assert result.index.is_unique


def test_minute_history_fails_closed_when_pagination_cap_is_exhausted(monkeypatch):
    import backend.main as main

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    frame = market_frame(start + pd.Timedelta(minutes=2)).iloc[-3:-1]
    monkeypatch.setattr(
        main.market_data, "candles_since",
        lambda *args, **kwargs: frame,
    )

    import pytest
    with pytest.raises(RuntimeError, match="pagination limit"):
        main._fetch_complete_minute_history(
            "BTC/USD", "crypto", start, start + pd.Timedelta(days=365),
            max_pages=1,
        )



def test_supervisor_persists_provider_scoped_minute_candles_before_processing(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc), price=101.0)
    frame.attrs["provider"] = "CCXT/kraken"
    broker.positions["BTC/USD"].opened_at = frame.index[-5].isoformat()
    saved = []
    loaded = []

    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.market_data, "candles", lambda *args: frame)
    monkeypatch.setattr(main.cloud_store, "enabled", True)
    monkeypatch.setattr(
        main.cloud_store, "save_market_candles",
        lambda *args, **kwargs: saved.append((args, kwargs)) or len(frame),
    )
    monkeypatch.setattr(
        main.cloud_store, "load_market_candles",
        lambda *args, **kwargs: loaded.append((args, kwargs)) or [],
    )
    monkeypatch.setattr(main.store, "log", lambda *args: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)
    monkeypatch.setattr(main, "notify", lambda *args: {"sent": False})

    result = main.supervise_open_positions_once()

    assert saved
    assert loaded
    assert saved[0][0][0:4] == ("BTC/USD", "crypto", "1m", "CCXT/kraken")
    assert result["processed_bars"] >= 1


def test_supervisor_does_not_advance_position_when_candle_persistence_fails(monkeypatch):
    import backend.main as main
    from datetime import datetime, timezone

    broker = configured_broker()
    frame = market_frame(datetime.now(timezone.utc), price=101.0)
    frame.attrs["provider"] = "CCXT/kraken"
    position = broker.positions["BTC/USD"]
    position.opened_at = frame.index[-5].isoformat()
    original_last_processed = position.last_processed_bar
    loaded = []

    def fail_save(*args, **kwargs):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.market_data, "candles_since", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main.cloud_store, "enabled", True)
    monkeypatch.setattr(main.cloud_store, "save_market_candles", fail_save)
    monkeypatch.setattr(
        main.cloud_store, "load_market_candles",
        lambda *args, **kwargs: loaded.append(True) or [],
    )
    monkeypatch.setattr(main.store, "log", lambda *args: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)

    result = main.supervise_open_positions_once()

    assert result["errors"] == 1
    assert result["processed_bars"] == 0
    assert broker.positions["BTC/USD"].last_processed_bar == original_last_processed
    assert "BTC/USD" in broker.positions
    assert loaded == []


def test_minute_history_refuses_to_mix_providers_across_pages(monkeypatch):
    import backend.main as main
    import pytest

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    first = market_frame(start + pd.Timedelta(minutes=2)).iloc[-3:-1].copy()
    second = market_frame(start + pd.Timedelta(minutes=4)).iloc[-3:-1].copy()
    first.attrs["provider"] = "CCXT/kraken"
    second.attrs["provider"] = "Yahoo Finance"
    calls = []

    def fetch(*args, **kwargs):
        calls.append(True)
        return first if len(calls) == 1 else second

    monkeypatch.setattr(main.market_data, "candles_since", fetch)

    with pytest.raises(RuntimeError, match="changed providers"):
        main._fetch_complete_minute_history(
            "BTC/USD", "crypto", start, start + pd.Timedelta(minutes=5)
        )
