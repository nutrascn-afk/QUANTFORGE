import os
import httpx

def notify(message:str):
    token=os.getenv("TELEGRAM_BOT_TOKEN","");chat=os.getenv("TELEGRAM_CHAT_ID","")
    if not token or not chat:return {"sent":False,"reason":"Telegram is not configured."}
    with httpx.Client(timeout=10) as client:
        response=client.post(f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id":chat,"text":message})
        response.raise_for_status()
    return {"sent":True}
