import asyncio

from backend.ai_providers import _extract_text, _prompt, provider_status, run_independent_reviews


def test_extract_text_from_openai_compatible_response():
    assert _extract_text({"choices":[{"message":{"content":"  análisis correcto  "}}]}) == "análisis correcto"


def test_extract_text_rejects_empty_response():
    try:
        _extract_text({"choices":[{"message":{"content":""}}]})
    except RuntimeError as exc:
        assert "empty content" in str(exc)
    else:
        raise AssertionError("empty response should be rejected")


def test_prompt_is_advisory_and_bounds_input():
    prompt = _prompt([{"symbol":"BTC/USD"}], {"context":"dato"})
    assert "no autorices operaciones" in prompt
    assert "PAPER TRADING" in prompt


def test_provider_status_never_exposes_keys():
    status = provider_status("secret-groq", "openai/gpt-oss-120b", "secret-router", "openrouter/free")
    assert status["groq"]["configured"] is True
    assert status["openrouter"]["configured"] is True
    assert "secret-groq" not in str(status)
    assert "secret-router" not in str(status)


def test_unconfigured_providers_do_not_make_network_calls():
    result = asyncio.run(run_independent_reviews([{"symbol":"BTC/USD"}], {}, "", "", "", ""))
    assert result["successful_independent_providers"] == 0
    assert result["providers"]["groq"]["status"] == "not_configured"
    assert result["providers"]["openrouter"]["status"] == "not_configured"

def test_paid_or_unapproved_models_are_blocked_without_network_calls():
    result = asyncio.run(run_independent_reviews(
        [{"symbol":"BTC/USD"}], {}, "groq-key", "paid-or-unknown-model",
        "router-key", "some-provider/paid-model"
    ))
    assert result["providers"]["groq"]["status"] == "blocked"
    assert result["providers"]["openrouter"]["status"] == "blocked"
    assert result["successful_independent_providers"] == 0
