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

    with pytest.raises(RuntimeError, match="no available free model"):
        asyncio.run(providers._review(
            "OpenRouter", providers.OPENROUTER_ENDPOINT, "test-key",
            "openrouter/free", [{"symbol": "LTC/USD"}], {},
        ))

    assert manager.reserved == 0
    assert len(manager.records) == 1
    assert manager.records[0][0] == "error"
    assert manager.records[0][1] is None

def test_openrouter_retries_only_catalogued_free_fallback_models(monkeypatch):
    attempts = []

    async def fake_review(provider, endpoint, api_key, model, signals, context):
        attempts.append(model)
        if model == "openrouter/free":
            raise providers.OpenRouterNoFreeModel("no available free model")
        return {"status": "complete", "provider": provider, "model": model, "report": "review"}

    async def fake_models(_key, limit=3):
        return ["vendor/model-a:free", "vendor/model-b:free"][:limit]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "complete"
    assert result["model"] == "vendor/model-a:free"
    assert result["fallback_used"] is True
    assert attempts == ["openrouter/free", "vendor/model-a:free"]


def test_openrouter_free_model_discovery_rejects_paid_and_unmarked_models(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [
                {"id": "vendor/paid-model", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "vendor/free-model:free", "pricing": {"prompt": "0", "completion": "0"},
                 "architecture": {"output_modalities": ["text"]},
                 "supported_parameters": ["temperature", "max_tokens"]},
                {"id": "vendor/not-free:free", "pricing": {"prompt": "0.000001", "completion": "0"}},
                {"id": "scaledown/toolcall:free", "name": "ScaleDown Toolcall",
                 "description": "Constrained decoding model; only returns the tool call.",
                 "architecture": {"output_modalities": ["text"]},
                 "supported_parameters": ["temperature", "max_tokens"],
                 "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "~recursive/flint-latest:free", "name": "Recursive Flint Free",
                 "description": "A text model.",
                 "architecture": {"output_modalities": ["text"]},
                 "supported_parameters": ["temperature", "max_tokens"],
                 "pricing": {"prompt": "0", "completion": "0"}},
            ]}

    class Client:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, *args, **kwargs):
            return Response()

    providers._openrouter_free_models_cache.update({"checked_at": 0.0, "models": []})
    monkeypatch.setattr(providers.httpx, "AsyncClient", Client)

    models = asyncio.run(providers.openrouter_free_models("test-key"))
    assert models == ["vendor/free-model:free", "~recursive/flint-latest:free"]


def test_openrouter_empty_router_choices_triggers_free_model_fallback(monkeypatch):
    attempts = []

    async def fake_review(provider, endpoint, api_key, model, signals, context):
        attempts.append(model)
        if model == "openrouter/free":
            raise RuntimeError("provider returned no choices")
        return {"status": "complete", "provider": provider, "model": model, "report": "review"}

    async def fake_models(_key, limit=3):
        return ["vendor/model-a:free"][:limit]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "complete"
    assert result["fallback_used"] is True
    assert attempts == ["openrouter/free", "vendor/model-a:free"]


def test_openrouter_quota_exhaustion_does_not_trigger_fallback_discovery(monkeypatch):
    attempts = []
    discoveries = []

    async def fake_review(provider, endpoint, api_key, model, signals, context):
        attempts.append(model)
        raise AIQuotaExceeded("quota exhausted")

    async def fake_models(_key, limit=3):
        discoveries.append(limit)
        return ["vendor/model-a:free"]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "budget_exhausted"
    assert attempts == ["openrouter/free"]
    assert discoveries == []


def test_openrouter_quota_exhaustion_stops_candidate_fallback(monkeypatch):
    attempts = []

    async def fake_review(provider, endpoint, api_key, model, signals, context):
        attempts.append(model)
        if model == "openrouter/free":
            raise providers.OpenRouterNoFreeModel("no route")
        raise AIQuotaExceeded("quota exhausted")

    async def fake_models(_key, limit=3):
        return ["vendor/model-a:free", "vendor/model-b:free"]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "budget_exhausted"
    assert attempts == ["openrouter/free", "vendor/model-a:free"]

def test_openrouter_upstream_429_fails_over_to_another_free_model(monkeypatch):
    attempts = []

    def upstream_429():
        request = providers.httpx.Request("POST", providers.OPENROUTER_ENDPOINT)
        response = providers.httpx.Response(
            429,
            request=request,
            json={"error": {"message": "provider rate limit",
                            "metadata": {"provider_code": 429, "provider_name": "example"}}},
        )
        return providers.httpx.HTTPStatusError("429", request=request, response=response)

    async def fake_review(provider, endpoint, api_key, model, signals, context,
                          bypass_provider_cooldown=False):
        attempts.append((model, bypass_provider_cooldown))
        if model == "openrouter/free":
            raise upstream_429()
        return {"status": "complete", "provider": provider, "model": model, "report": "review"}

    async def fake_models(_key, limit=3):
        return ["vendor/model-a:free", "vendor/model-b:free"][:limit]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "complete"
    assert result["fallback_reason"] == "upstream_rate_limit"
    assert attempts == [("openrouter/free", False), ("vendor/model-a:free", True)]


def test_openrouter_global_429_does_not_cycle_free_models(monkeypatch):
    attempts = []
    discoveries = []

    def global_429():
        request = providers.httpx.Request("POST", providers.OPENROUTER_ENDPOINT)
        response = providers.httpx.Response(
            429,
            request=request,
            headers={"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "0"},
            json={"error": {"message": "free model daily limit reached",
                            "metadata": {"error_type": "rate_limit_exceeded"}}},
        )
        return providers.httpx.HTTPStatusError("429", request=request, response=response)

    async def fake_review(provider, endpoint, api_key, model, signals, context,
                          bypass_provider_cooldown=False):
        attempts.append((model, bypass_provider_cooldown))
        raise global_429()

    async def fake_models(_key, limit=3):
        discoveries.append(limit)
        return ["vendor/model-a:free"]

    monkeypatch.setattr(providers, "_review", fake_review)
    monkeypatch.setattr(providers, "openrouter_free_models", fake_models)

    result = asyncio.run(providers._safe_openrouter_review(
        "test-key", "openrouter/free", [{"symbol": "LTC/USD"}], {}
    ))

    assert result["status"] == "error"
    assert result["error"] == "HTTP 429"
    assert attempts == [("openrouter/free", False)]
    assert discoveries == []

