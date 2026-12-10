"""Optional Telegram polling controller. Run separately: python -m telegram_bot.control"""
import os,time,requests
from dotenv import load_dotenv
load_dotenv()

API=os.getenv("QUANTFORGE_URL","http://127.0.0.1:8000")
TOKEN=os.getenv("TELEGRAM_BOT_TOKEN","")
CHAT=os.getenv("TELEGRAM_CHAT_ID","")

def send(text):
    requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",json={"chat_id":CHAT,"text":text},timeout=10).raise_for_status()

def main():
    if not TOKEN or not CHAT:raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
    offset=0
    while True:
        try:
            data=requests.get(f"https://api.telegram.org/bot{TOKEN}/getUpdates",params={"timeout":25,"offset":offset},timeout=30).json()
            for update in data.get("result",[]):
                offset=update["update_id"]+1
                msg=update.get("message",{});chat=str(msg.get("chat",{}).get("id",""))
                if chat!=CHAT:continue
                command=msg.get("text","").split()[0].lower()
                if command=="/status":
                    s=requests.get(API+"/api/state",timeout=8).json()
                    send(f"QUANTFORGE PAPER\nEquity: {s['equity']}\nCash: {s['cash']}\nPositions: {len(s['open_positions'])}\nLock: {s['lock_reason']}")
                elif command=="/positions":
                    s=requests.get(API+"/api/state",timeout=8).json();send(str(s["open_positions"])[:3500])
                elif command=="/pause":
                    requests.post(API+"/api/pause",timeout=8);send("Paper scanner paused.")
                elif command=="/resume":
                    r=requests.post(API+"/api/resume",timeout=8)
                    send("Paper scanner resumed." if r.ok else "Risk lock remains active; cannot resume.")
                else:send("Commands: /status /positions /pause /resume /help")
        except Exception as exc:
            print("Telegram polling error:",exc);time.sleep(5)

if __name__=="__main__":main()
