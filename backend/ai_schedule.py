"""Scheduling helpers for the daily AI review."""

from datetime import datetime, timedelta, timezone


def daily_review_due(now, last_review_ts, grace_minutes=15):
    """Run once per UTC review day, including a short post-midnight recovery window."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)

    if now.hour == 23 and now.minute >= 55:
        review_day = now.date()
    elif now.hour == 0 and now.minute <= grace_minutes:
        review_day = (now - timedelta(days=1)).date()
    else:
        return False

    if not last_review_ts:
        return True
    try:
        last = datetime.fromisoformat(str(last_review_ts).replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        last = last.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return True

    last_review_day = last.date()
    if last.hour == 0 and last.minute <= grace_minutes:
        last_review_day = (last - timedelta(days=1)).date()
    return last_review_day != review_day
