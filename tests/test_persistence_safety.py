from types import SimpleNamespace

from backend.persistence_safety import lock_broker_on_restore_failure


def test_restore_failure_locks_paper_broker():
    broker = SimpleNamespace(paused=False, lock_reason=None)
    assert lock_broker_on_restore_failure(broker, ["Paper state restore failed"])
    assert broker.paused is True
    assert "Supabase persistence restore failed" in broker.lock_reason


def test_successful_restore_does_not_change_broker_controls():
    broker = SimpleNamespace(paused=False, lock_reason=None)
    assert lock_broker_on_restore_failure(broker, []) is False
    assert broker.paused is False
    assert broker.lock_reason is None
