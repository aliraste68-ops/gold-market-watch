import os
import requests

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_message(message):
    if not TOKEN or not CHAT_ID:
        raise ValueError("Telegram credentials are missing")

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"

    response = requests.post(
        url,
        data={
            "chat_id": CHAT_ID,
            "text": message
        },
        timeout=20
    )

    response.raise_for_status()
    return response.json()

if __name__ == "__main__":
    send_message("ربات دیده‌بان طلا آماده اتصال است.")
