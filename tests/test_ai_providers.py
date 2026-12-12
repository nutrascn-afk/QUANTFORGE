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


def test_malformed_provider_json_releases_reserved_quota(monkeypatch):
    class TrackingQuotaManager:
        def __init__(self):
            self.reserved = 0
            self.records = []

        def reserve(self, *args, **kwargs):
            self.reserved += 1

        def record(self, provider, model, status, **kwargs):
            self.reserved -= 1
            self.records.append((provider, model, status, kwargs))

    class Response:
        headers = {}

        def raise_for_status(self):
            return None

        def json(self):
            raise ValueError("malformed json")

    class Client:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, *args, **kwargs):
            return Response()

    manager = TrackingQuotaManager()
    monkeypatch.setattr(providers, "_quota_manager", manager)
    monkeypatch.setattr(providers.httpx, "AsyncClient", Client)

    with pytest.raises(ValueError):
        asyncio.run(providers._review(
            "Groq", providers.GROQ_ENDPOINT, "test-key",
            "openai/gpt-oss-120b", [{"symbol": "BTC/USD"}], {},
        ))

    assert manager.reserved == 0
    assert manager.records[0][2] == "error"
    assert manager.records[0][3]["error"] == "invalid_provider_response"


def test_http_200_without_choices_is_not_counted_as_success(monkeypatch):
    class TrackingQuotaManager:
        def __init__(self):
            self.reserved = 0
            self.records = []

        def reserve(self, *args, **kwargs):
            self.reserved += 1

        def record(self, provider, model, status, usage=None, **kwargs):
            self.reserved -= 1
            self.records.append((status, usage, kwargs))

    class Response:
        headers = {}

        def raise_for_status(self):
            return None

        def json(self):
            return {"error": {"message": "No available free model"}, "usage": {"total_tokens": 10}}

    class Client:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, *args, **kwargs):
            return Response()

    async def key_status(_key):
        return {"status": "available", "is_free_tier": True,
                "free_model_daily_requests": {"limit": 50, "remaining": 40}}

    manager = TrackingQuotaManager()
    monkeypatch.setattr(providers, "openrouter_key_status", key_status)
    monkeypatch.setattr(providers, "_quota_manager", manager)
    monkeypatch.setattr(providers.httpx, "AsyncClient", Client)

    with pytest.raises(RuntimeError, match="no choices"):
        asyncio.run(providers._review(
            "OpenRouter", providers.OPENROUTER_ENDPOINT, "test-key",
            "openrouter/free", [{"symbol": "LTC/USD"}], {},
        ))

    assert manager.reserved == 0
    assert len(manager.records) == 1
    assert manager.records[0][0] == "error"
    assert manager.records[0][1] is None
