"""Failure-isolated telemetry helper for the long-lived position supervisor."""


def log_supervision_loop_error(log, error):
    """Try to persist a loop error without allowing telemetry to kill the loop.

    SQLite can be locked by another writer at the exact moment the supervisor
    handles an exception. Logging that secondary failure must not escape the
    loop and permanently stop position supervision.
    """
    try:
        log("position_supervision_loop_error", {"error": str(error)})
    except Exception:
        return False
    return True
