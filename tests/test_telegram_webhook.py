from backend.telegram import verify_webhook_secret, webhook_secret


def test_webhook_secret_is_deterministic_and_not_the_bot_token():
    token = "123456:example-token"
    value = webhook_secret(token)
    assert len(value) == 64
    assert value != token
    assert value == webhook_secret(token)


def test_configured_webhook_secret_is_used_and_verified(monkeypatch):
    secret = "a" * 48
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:example-token")
    assert webhook_secret() == secret
    assert verify_webhook_secret(secret)
    assert not verify_webhook_secret("wrong-secret")


def test_empty_token_has_no_webhook_secret(monkeypatch):
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert webhook_secret() == ""
    assert not verify_webhook_secret("anything")
