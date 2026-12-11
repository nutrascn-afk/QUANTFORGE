from backend.telegram import webhook_secret


def test_webhook_secret_is_deterministic_and_not_the_bot_token():
    token = "123456:example-token"
    value = webhook_secret(token)
    assert len(value) == 64
    assert value != token
    assert value == webhook_secret(token)


def test_empty_token_has_no_webhook_secret():
    assert webhook_secret("") == ""
