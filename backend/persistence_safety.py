"""Fail-closed safeguards for paper-state persistence and position supervision."""

from datetime import datetime, timezone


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


def position_supervision_allows_entries(cycle, open_positions_count, now=None,
                                        stale_after_seconds=180):
    """Fail closed on new entries while any open position lacks fresh supervision.

    Existing positions are never changed here. The supervisor continues running
    independently and may clear this gate after a clean, complete cycle.
    """
    try:
        count = int(open_positions_count)
    except (TypeError, ValueError, OverflowError):
        return False, "Open-position count is unknown; new paper entries are blocked."
    if count <= 0:
        return True, ""
    if not isinstance(cycle, dict) or not cycle.get("ts"):
        return False, "Position supervision has not completed; new paper entries are blocked."
    try:
        timestamp = datetime.fromisoformat(str(cycle["ts"]).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        age = (current - timestamp).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return False, "Position supervision timestamp is invalid; new paper entries are blocked."
    if age < -30:
        return False, "Position supervision timestamp is in the future; new paper entries are blocked."
    if age > stale_after_seconds:
        return False, "Position supervision is stale; new paper entries are blocked."
    try:
        seen = int(cycle.get("positions_seen", 0) or 0)
        problems = any(int(cycle.get(key, 0) or 0) > 0
                       for key in ("errors", "stale_data", "history_gaps"))
    except (TypeError, ValueError, OverflowError):
        return False, "Position supervision diagnostics are invalid; new paper entries are blocked."
    if problems:
        return False, "An open position has a supervision error or history gap; new paper entries are blocked."
    if seen < count:
        return False, "Not all open positions have completed a supervision cycle; new paper entries are blocked."
    return True, ""
