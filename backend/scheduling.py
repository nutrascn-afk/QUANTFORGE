"""Small scheduling helpers for long-running background loops."""


def next_cycle_sleep(interval_seconds, elapsed_seconds):
    """Return sleep needed to keep a start-to-start interval, with a 1s floor."""
    interval = max(1.0, float(interval_seconds))
    elapsed = max(0.0, float(elapsed_seconds))
    return max(1.0, interval - elapsed)
