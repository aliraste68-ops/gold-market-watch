import os
import json
import urllib.request
import urllib.parse
from datetime import datetime

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"


def get_json(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "GoldWatch/1.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def send_telegram(message):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message
    }).encode()

    req = urllib.request.Request(url, data=data)

    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram delivery failed")


def get_candle(interval, label):
    params = urllib.parse.urlencode({
        "interval": interval,
        "limit": 5
    })

    url = f"{BASE}/{SYMBOL}/ohlc?{params}"
    result = get_json(url)

    candles = result.get("bars", [])

    if not candles:
        raise RuntimeError(f"No candle data for {label}")

    closed = [c for c in candles if not c.get("isOpen", False)]

    if not closed:
        raise RuntimeError(f"No closed candle for {label}")

    candle = max(closed, key=lambda x: x["openTime"])

    return (
        f"⏱ تایم‌فریم {label}\n"
        f"زمان: {candle['openTime']}\n"
        f"Open: {float(candle['open']):.2f}\n"
        f"High: {float(candle['high']):.2f}\n"
        f"Low: {float(candle['low']):.2f}\n"
        f"Close: {float(candle['close']):.2f}"
    )


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Missing Telegram Secrets")

    reports = [
        get_candle("30m", "۳۰ دقیقه"),
        get_candle("5m", "۵ دقیقه"),
        get_candle("1m", "۱ دقیقه")
    ]

    message = (
        "🟡 دیده‌بان طلا | اتصال آزمایشی\n"
        f"نماد: {SYMBOL}\n"
        "منبع داده: BiQuote\n\n"
        + "\n\n".join(reports)
        + "\n\nاین پیام گزارش داده است، نه سیگنال معاملاتی."
    )

    send_telegram(message)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        send_telegram(
            "⚠️ خطا در دریافت اطلاعات طلا:\n"
            + str(error)[:800]
        )
        raise
