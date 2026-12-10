from backend.paper import PaperBroker
from backend.strategy import Signal


def test_paper_positions_preserve_market_across_snapshot_restore():
    broker=PaperBroker(balance=10000)
    signal=Signal(symbol="EURUSD=X",side="long",price=1.1,stop=1.09,target=1.13,
        confidence=.8,strategy="test",reason="test",market="forex")
    result=broker.open(signal)
    assert result["opened"] is True
    assert broker.positions["EURUSD=X"].market=="forex"
    snapshot=broker.export_state()
    restored=PaperBroker(balance=10000)
    restored.restore_state(snapshot)
    assert restored.positions["EURUSD=X"].market=="forex"


def test_old_position_snapshots_default_to_crypto_market():
    broker=PaperBroker(balance=10000)
    snapshot=broker.export_state()
    snapshot["positions"]=[{"symbol":"BTC/USD","side":"long","quantity":1,"entry":100,
        "stop":90,"target":130,"margin":100,"entry_fee":0,"opened_at":"2025-01-01T00:00:00Z","strategy":"legacy"}]
    restored=PaperBroker(balance=10000)
    restored.restore_state(snapshot)
    assert restored.positions["BTC/USD"].market=="crypto"
