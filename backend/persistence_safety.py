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
