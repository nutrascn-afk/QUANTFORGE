import asyncio

from backend.ai_providers import openrouter_key_status


def test_openrouter_key_status_does_not_call_without_key():
    result = asyncio.run(openrouter_key_status(""))
    assert result == {"configured": False, "status": "not_configured"}


def test_openrouter_key_status_returns_only_safe_budget_fields(monkeypatch):
    import backend.ai_providers as providers

    providers._openrouter_key_status_cache.update({"checked_at": 0.0, "data": None})

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": {
                "limit": 10,
                "limit_remaining": 7.5,
                "usage": 2.5,
                "usage_daily": 0.5,
                "usage_weekly": 1.2,
                "usage_monthly": 2.5,
                "limit_reset": "daily",
                "is_free_tier": False,
                "key": "must-not-be-returned",
            }}

    class Client:
        def __init__(self, timeout):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            assert url == "https://openrouter.ai/api/v1/key"
            assert headers["Authorization"] == "Bearer secret"
            return Response()

    monkeypatch.setattr(providers.httpx, "AsyncClient", Client)
    result = asyncio.run(openrouter_key_status("secret"))
    assert result["status"] == "available"
    assert result["limit_remaining_usd"] == 7.5
    assert result["usage_daily_usd"] == 0.5
    assert "key" not in result
