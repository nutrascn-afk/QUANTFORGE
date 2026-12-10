from types import SimpleNamespace

from backend import news


def test_headlines_deduplicate_and_filter_low_quality_entries(monkeypatch):
    entries = [
        {"title": "Central bank raises interest rates today", "link": "https://example.com/a", "published": "2026-12-10"},
        {"title": "  CENTRAL BANK RAISES INTEREST RATES TODAY  ", "link": "https://example.com/b", "published": "2026-12-10"},
        {"title": "Too short", "link": "https://example.com/c"},
        {"title": "A valid headline without a source link or destination"},
    ]
    monkeypatch.setattr(news.feedparser, "parse", lambda url: SimpleNamespace(entries=entries, bozo=False))
    result = news.headlines(feeds=["https://feed-one.example/rss"], limit=20)
    assert len(result["items"]) == 1
    assert result["duplicates_removed"] == 1
    assert result["low_quality_removed"] == 2
    assert result["items"][0]["quality"] == "complete"
    assert result["items"][0]["source"] == "feed-one.example"
    assert "not fact checking" in result["quality_policy"]
