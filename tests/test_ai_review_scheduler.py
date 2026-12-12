from datetime import datetime, timedelta, timezone

import backend.main as main


def test_auto_review_interval_uses_last_review_event_not_recent_window(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=12)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.isoformat()} if kind == "ai_auto_committee_review" else None,
    )
    monkeypatch.setattr(
        main.store, "recent",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("recent window must not be used")),
    )

    assert main._automatic_ai_review_due(now=now) is False


def test_auto_review_becomes_due_after_configured_interval(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=31)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.isoformat()} if kind == "ai_auto_committee_review" else None,
    )

    assert main._automatic_ai_review_due(now=now) is True


def test_auto_review_is_due_when_no_previous_review_exists(monkeypatch):
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(main.store, "last_event", lambda kind: None)

    assert main._automatic_ai_review_due(
        now=datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    ) is True


def test_auto_review_interprets_naive_persisted_timestamp_as_utc(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=31)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.replace(tzinfo=None).isoformat()} if kind == "ai_auto_committee_review" else None,
    )

    assert main._automatic_ai_review_due(now=now) is True
