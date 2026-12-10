from backend.telegram import notify

def test_telegram_is_optional_without_credentials(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN",raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID",raising=False)
    result=notify("test")
    assert result["sent"] is False
