from types import SimpleNamespace

from backend.persistence_safety import lock_broker_on_restore_failure, cloud_persistence_allows_entries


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


def test_cloud_persistence_failure_blocks_new_entries():
    cloud = SimpleNamespace(enabled=True, last_error="event append failed")
    assert cloud_persistence_allows_entries(cloud) is False


def test_cloud_persistence_recovery_allows_new_entries():
    cloud = SimpleNamespace(enabled=True, last_error=None)
    assert cloud_persistence_allows_entries(cloud) is True


def test_local_mode_without_cloud_store_is_not_blocked_by_cloud_guard():
    cloud = SimpleNamespace(enabled=False, last_error=None)
    assert cloud_persistence_allows_entries(cloud) is True
