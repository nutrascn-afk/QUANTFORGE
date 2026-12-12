import numpy as np
import pandas as pd
import pytest
from backend.indicators import ema,rsi,atr,validate_ohlcv
from backend.risk import size_position
from backend.paper import PaperBroker
from backend.strategy import Signal
from backend.backtest import run_backtest

def candles(n=240):
 idx=pd.date_range("2024-01-01",periods=n,freq="h",tz="UTC")
 close=100+np.linspace(0,25,n)+np.sin(np.arange(n)/5)*2
 return pd.DataFrame({"open":close-.3,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)

def test_indicators_are_valid():
 f=candles();assert ema(f.close,20).iloc[-1]>0
 assert 0<=rsi(f.close).iloc[-1]<=100 and atr(f).iloc[-1]>0

def test_invalid_ohlcv_rejected():
 with pytest.raises(ValueError):validate_ohlcv(pd.DataFrame())

def test_position_sizing_obeys_limits():
 d=size_position(10000,100,95,.01,.2)
 assert d.allowed and d.quantity*5<=100+1e-9 and d.quantity*100<=2000+1e-9

def test_paper_broker_fees_and_margin_accounting():
 b=PaperBroker(balance=10000,fee_rate=.001,spread_bps=0,slippage_bps=0)
 s=Signal("TEST","long",100,95,115,.7,"test","unit")
 assert b.open(s)["opened"] and b.cash<10000
 closed=b.close("TEST",110);assert closed["closed"] and closed["pnl"]>0 and closed["strategy"]=="test"
 assert b.cash>10000 and not b.state()["open_positions"]

def test_duplicate_position_is_blocked():
 b=PaperBroker();s=Signal("TEST","long",100,95,115,.7,"test","unit")
 assert b.open(s)["opened"] and not b.open(s)["opened"]

def test_backtest_reproducible():
 f=candles();a=run_backtest(f);assert a==run_backtest(f)
 assert a["initial_balance"]==10000 and "return_pct" in a

def test_unrealized_loss_triggers_daily_risk_lock():
 b=PaperBroker(balance=10000,fee_rate=0,spread_bps=0,slippage_bps=0,
               risk_fraction=.5,max_exposure=.9,max_daily_loss=.01,max_drawdown=.5)
 s=Signal("TEST","long",100,95,115,.7,"test","unit")
 assert b.open(s)["opened"]
 b.mark("TEST",98)
 assert b.state()["lock_reason"]=="Daily loss limit reached."

def test_exposure_limit_is_portfolio_wide():
 b=PaperBroker(balance=10000,fee_rate=0,spread_bps=0,slippage_bps=0,
               risk_fraction=.5,max_exposure=.25)
 a=Signal("A","long",100,95,115,.7,"test","unit")
 z=Signal("B","long",100,95,115,.7,"test","unit")
 first=b.open(a)
 assert first["opened"]
 assert first["quantity"]*100<=2500+1e-9
 assert not b.open(z)["opened"]


def test_position_sizing_rejects_non_finite_or_invalid_limits():
    for args in [
        (float("nan"), 100, 95, .01, .2, 0),
        (10000, float("inf"), 95, .01, .2, 0),
        (10000, 100, 95, float("nan"), .2, 0),
        (10000, 100, 95, .01, 1.0, 0),
        (10000, 100, 95, .01, .2, float("inf")),
    ]:
        decision = size_position(*args)
        assert not decision.allowed and decision.quantity == 0


def test_paper_broker_rejects_invalid_long_and_short_geometry():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    invalid_long = Signal("BAD-LONG", "long", 100, 101, 110, .8, "test", "bad stop")
    invalid_short = Signal("BAD-SHORT", "short", 100, 90, 110, .8, "test", "bad target")
    assert not broker.open(invalid_long)["opened"]
    assert not broker.open(invalid_short)["opened"]
    assert not broker.positions


def test_paper_broker_rejects_non_finite_signal_and_risk_scale():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("NAN", "long", float("nan"), 90, 110, .8, "test", "bad price")
    valid = Signal("VALID", "long", 100, 90, 110, .8, "test", "valid")
    assert not broker.open(signal)["opened"]
    assert not broker.open(valid, risk_scale=float("nan"))["opened"]
    assert not broker.positions


def test_invalid_mark_or_close_price_never_corrupts_or_discards_position():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = Signal("SAFE", "long", 100, 90, 110, .8, "test", "valid")
    assert broker.open(signal)["opened"]
    assert broker.mark("SAFE", float("nan"))["closed"] is False
    assert broker.close("SAFE", float("inf"))["closed"] is False
    assert "SAFE" in broker.positions
    assert broker.state()["equity"] is not None


def test_persistent_pause_is_a_kill_switch_and_blocks_new_entries():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    broker.paused = True
    signal = Signal("STOPPED", "long", 100, 90, 110, .8, "test", "valid")
    assert not broker.open(signal)["opened"]
    snapshot = broker.export_state()
    restored = PaperBroker()
    restored.restore_state(snapshot)
    assert restored.risk_status()["kill_switch_active"] is True
    assert not restored.open(signal)["opened"]


def test_restore_rejects_non_finite_persisted_marks():
    broker = PaperBroker()
    snapshot = broker.export_state()
    snapshot["marks"] = {"BTC/USD": float("nan")}
    with pytest.raises(ValueError):
        PaperBroker().restore_state(snapshot)
