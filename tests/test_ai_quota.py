from backend.ai_quota import AIQuotaExceeded, AIQuotaManager


class FakeStore:
    def __init__(self):
        self.events = []

    def ai_quota_usage_today(self, provider, day):
        rows = [e for e in self.events if e["provider"] == provider]
        return {
            "requests": len(rows),
            "tokens": sum(int((e.get("usage") or {}).get("total_tokens") or 0) for e in rows),
        }

    def log(self, kind, payload):
        assert kind == "ai_quota_usage"
        self.events.append(payload)


def test_observe_only_mode_does_not_invent_provider_limits(monkeypatch):
    for provider in ("GEMINI", "GROQ", "OPENROUTER"):
        monkeypatch.delenv(f"AI_{provider}_DAILY_REQUESTS", raising=False)
        monkeypatch.delenv(f"AI_{provider}_DAILY_TOKENS", raising=False)
    manager = AIQuotaManager(FakeStore())
    manager.reserve("groq", "model", 900)
    manager.record("groq", "model", "success", {"total_tokens": 123}, max_tokens=900)
    status = manager.status()["providers"]["groq"]
    assert status["requests_today"] == 1
    assert status["tokens_today"] == 123
    assert status["configured_daily_request_cap"] is None
    assert status["mode"] == "provider_native_limits"


def test_configured_daily_request_budget_blocks_excess(monkeypatch):
    monkeypatch.setenv("AI_GROQ_DAILY_REQUESTS", "1")
    manager = AIQuotaManager(FakeStore())
    manager.reserve("groq", "model", 900)
    manager.record("groq", "model", "success", {"total_tokens": 10})
    try:
        manager.reserve("groq", "model", 900)
    except AIQuotaExceeded as exc:
        assert "request budget exhausted" in str(exc)
    else:
        raise AssertionError("daily request budget should block the second call")


def test_configured_daily_token_budget_blocks_oversized_request(monkeypatch):
    monkeypatch.setenv("AI_GEMINI_DAILY_TOKENS", "100")
    manager = AIQuotaManager(FakeStore())
    try:
        manager.reserve("gemini", "model", 101)
    except AIQuotaExceeded as exc:
        assert "token budget exhausted" in str(exc)
    else:
        raise AssertionError("token budget should block oversized request")


def test_provider_rate_limit_applies_cooldown(monkeypatch):
    manager = AIQuotaManager(FakeStore())
    manager.reserve("openrouter", "model", 900)
    manager.record("openrouter", "model", "rate_limited",
                   rate_limits={"retry_after_seconds": "30"})
    try:
        manager.reserve("openrouter", "model", 900)
    except AIQuotaExceeded as exc:
        assert "temporarily paused" in str(exc)
    else:
        raise AssertionError("provider cooldown should prevent immediate retry")
