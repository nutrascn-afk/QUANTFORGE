import hashlib
import hmac
import os
import httpx


def webhook_secret(token=None):
    configured = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if token is None and configured:
        return configured
    value = token if token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value else ""


def verify_webhook_secret(supplied):
    expected = webhook_secret()
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


def configure_webhook():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    base_url = os.getenv("TELEGRAM_WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL", "")
    if not token or not chat:
        return {"configured": False, "reason": "Telegram credentials are missing."}
    if not base_url:
        return {"configured": False, "reason": "Public service URL is unavailable."}
    url = base_url.rstrip("/") + "/api/telegram/webhook"
    payload = {
        "url": url,
        "secret_token": webhook_secret(),
        "allowed_updates": ["message"],
        "drop_pending_updates": False,
    }
    with httpx.Client(timeout=12) as client:
        response = client.post(f"https://api.telegram.org/bot{token}/setWebhook", json=payload)
        response.raise_for_status()
        result = response.json()
    if not result.get("ok"):
        raise RuntimeError("Telegram rejected webhook configuration.")
    return {"configured": True, "url": url}


def notify(message: str):
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return {"sent": False, "reason": "Telegram is not configured."}
    with httpx.Client(timeout=10) as client:
        response = client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": message},
        )
        response.raise_for_status()
    return {"sent": True}
