from datetime import datetime, timedelta, timezone

from backend.ai_quota import AIQuotaExceeded, AIQuotaManager


class FakeStore:
    def __init__(self):
        self.events = []
        self.provider_limits = {}
        self.provider_at = None
        self.provider_last_status = None

    def ai_quota_usage_today(self, provider, day):
        rows = [e for e in self.events if e["provider"] == provider]
        return {
            "requests": len(rows),
            "tokens": sum(int((e.get("usage") or {}).get("total_tokens") or 0) for e in rows),
            "provider_reported_limits": self.provider_limits,
            "provider_reported_at": self.provider_at,
            "provider_last_status": self.provider_last_status,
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


def test_provider_reported_empty_request_window_preempts_next_call():
    store = FakeStore()
    store.provider_limits = {"requests_remaining": "0", "requests_reset": "30s"}
    store.provider_at = datetime.now(timezone.utc).isoformat()
    manager = AIQuotaManager(store)
    try:
        manager.reserve("groq", "model", 100)
    except AIQuotaExceeded as exc:
        assert "provider-reported request window is exhausted" in str(exc)
    else:
        raise AssertionError("provider-reported exhausted request window should block")


def test_expired_provider_request_window_allows_next_call():
    store = FakeStore()
    store.provider_limits = {"requests_remaining": "0", "requests_reset": "30s"}
    store.provider_at = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    manager = AIQuotaManager(store)
    manager.reserve("groq", "model", 100)


def test_rate_limit_cooldown_survives_manager_restart():
    store = FakeStore()
    store.provider_last_status = "rate_limited"
    store.provider_limits = {"retry_after_seconds": "30"}
    store.provider_at = datetime.now(timezone.utc).isoformat()
    restarted_manager = AIQuotaManager(store)
    try:
        restarted_manager.reserve("gemini", "model", 100)
    except AIQuotaExceeded as exc:
        assert "persisted provider cooldown" in str(exc)
    else:
        raise AssertionError("persisted provider cooldown should block after restart")


def test_provider_request_reserve_keeps_fifteen_percent_headroom(monkeypatch):
    store = FakeStore()
    store.provider_limits = {
        "requests_limit": "100",
        "requests_remaining": "15",
        "requests_reset": "30s",
    }
    store.provider_at = datetime.now(timezone.utc).isoformat()
    manager = AIQuotaManager(store)
    try:
        manager.reserve("groq", "model", 100)
    except AIQuotaExceeded as exc:
        assert "15% safety reserve" in str(exc)
    else:
        raise AssertionError("request headroom reserve should block at 15 remaining of 100")


def test_provider_token_reserve_accounts_for_next_request(monkeypatch):
    store = FakeStore()
    store.provider_limits = {
        "tokens_limit": "8000",
        "tokens_remaining": "1600",
        "tokens_reset": "30s",
    }
    store.provider_at = datetime.now(timezone.utc).isoformat()
    manager = AIQuotaManager(store)
    try:
        manager.reserve("groq", "model", 500)
    except AIQuotaExceeded as exc:
        assert "15% safety reserve" in str(exc)
    else:
        raise AssertionError("token headroom reserve should include request reservation")


def test_provider_window_allows_calls_after_reset_even_if_reserve_was_reached():
    store = FakeStore()
    store.provider_limits = {
        "requests_limit": "100",
        "requests_remaining": "0",
        "requests_reset": "1s",
    }
    store.provider_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    AIQuotaManager(store).reserve("groq", "model", 100)
