import asyncio

import pytest

import backend.ai_providers as providers
from backend.ai_quota import AIQuotaExceeded


class FakeQuotaManager:
    def __init__(self, requests_today):
        self.requests_today = requests_today

    def status(self):
        return {"providers": {"openrouter": {"requests_today": self.requests_today}}}

    def reserve(self, *args, **kwargs):
        raise AssertionError("request should be blocked before provider call")


def test_openrouter_free_tier_preserves_fifteen_percent_daily_requests(monkeypatch):
    async def key_status(_key):
        return {"status": "available", "is_free_tier": True}

    monkeypatch.setattr(providers, "openrouter_key_status", key_status)
    monkeypatch.setattr(providers, "_quota_manager", FakeQuotaManager(43))

    with pytest.raises(AIQuotaExceeded, match="safety reserve"):
        asyncio.run(providers._review(
            "OpenRouter", providers.OPENROUTER_ENDPOINT, "test-key",
            "openrouter/free", [{"symbol": "BTC/USD"}], {},
        ))


def test_openrouter_free_tier_allows_usage_below_reserve(monkeypatch):
    async def key_status(_key):
        return {
            "status": "available",
            "is_free_tier": True,
            "free_model_daily_requests": {"limit": 50, "remaining": 10},
        }

    class ReserveThenStop:
        def reserve(self, *args, **kwargs):
            raise AIQuotaExceeded("test stop after preflight")

    monkeypatch.setattr(providers, "openrouter_key_status", key_status)
    monkeypatch.setattr(providers, "_quota_manager", ReserveThenStop())

    with pytest.raises(AIQuotaExceeded, match="test stop"):
        asyncio.run(providers._review(
            "OpenRouter", providers.OPENROUTER_ENDPOINT, "test-key",
            "openrouter/free", [{"symbol": "BTC/USD"}], {},
        ))
