from datetime import datetime, timezone

from backend.ai_schedule import daily_review_due


def test_daily_review_runs_at_2355_utc():
    now = datetime(2026, 12, 13, 23, 56, tzinfo=timezone.utc)
    assert daily_review_due(now, None) is True


def test_daily_review_recovers_after_midnight_if_service_wakes_late():
    now = datetime(2026, 12, 14, 0, 5, tzinfo=timezone.utc)
    assert daily_review_due(now, "2026-12-13T23:54:00+00:00") is False
    assert daily_review_due(now, "2026-12-12T23:55:00+00:00") is True


def test_daily_review_does_not_run_twice_for_same_review_day():
    now = datetime(2026, 12, 14, 0, 5, tzinfo=timezone.utc)
    assert daily_review_due(now, "2026-12-13T23:56:00+00:00") is False
    now_late = datetime(2026, 12, 14, 23, 56, tzinfo=timezone.utc)
    assert daily_review_due(now_late, "2026-12-14T00:05:00+00:00") is True


def test_daily_review_does_not_run_outside_window():
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert daily_review_due(now, None) is False
    before_window = datetime(2026, 12, 14, 23, 54, tzinfo=timezone.utc)
    assert daily_review_due(before_window, None) is False
    after_grace = datetime(2026, 12, 14, 0, 16, tzinfo=timezone.utc)
    assert daily_review_due(after_grace, None) is False
