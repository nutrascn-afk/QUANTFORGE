import pytest

from backend.config import Settings


def render_settings(**overrides):
    values = {
        "api_access_token": "qf-test-token-123456789012345678901234",
        "supabase_url": "https://example.supabase.co",
        "supabase_secret_key": "service-role-test-key",
        "bot_autorun": True,
        "gemini_api_key": "gemini-test-key",
        "ai_daily_review_enabled": True,
    }
    values.update(overrides)
    return Settings(**values)


def test_render_requires_supabase_for_durable_paper_state(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        render_settings(supabase_url="", supabase_secret_key="").validate()


def test_render_requires_automatic_scanning(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError, match="BOT_AUTORUN=true"):
        render_settings(bot_autorun=False).validate()


def test_render_requires_gemini_when_daily_review_is_enabled(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        render_settings(gemini_api_key="").validate()


def test_render_accepts_complete_paper_only_configuration(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    render_settings().validate()


def test_local_development_does_not_require_render_services(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    Settings().validate()
