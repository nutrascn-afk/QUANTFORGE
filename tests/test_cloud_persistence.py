import pytest
from backend.paper import PaperBroker

def test_paper_broker_state_round_trip():
    original = PaperBroker(10000)
    snapshot = original.export_state()
    restored = PaperBroker(10000)
    restored.restore_state(snapshot)
    assert restored.cash == original.cash
    assert restored.initial_balance == original.initial_balance
    assert restored.positions == {}
    assert restored.trades == []

def test_restore_rejects_unknown_snapshot_version():
    with pytest.raises(ValueError):
        PaperBroker().restore_state({"version": 99})
