"""Fail-closed safeguards for paper-state persistence recovery."""


def lock_broker_on_restore_failure(broker, restore_errors):
    """Prevent new paper activity if persisted state or event history did not restore."""
    if not restore_errors:
        return False
    broker.paused = True
    broker.lock_reason = (
        "Supabase persistence restore failed; paper trading is locked until "
        "a successful service restart restores the saved state."
    )
    return True


def cloud_persistence_allows_entries(cloud_store):
    """Block new paper entries while configured cloud persistence is degraded."""
    return not getattr(cloud_store, "enabled", False) or not getattr(cloud_store, "last_error", None)
