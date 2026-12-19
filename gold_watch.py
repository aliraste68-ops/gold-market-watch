
import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone, timedelta

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
API_KEY = os.getenv("ITICK_API_KEY")

BASE = "https://api-free.itick.org"
SYMBOL = "XAUUSD"
REGION = "GB"
TEHRAN = timezone(timedelta(hours=3, minutes=30))


def get_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"HTTP {error.code}: {details[:500]}"
        )

def send_telegram(message):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message
    }).encode()

    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=25) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram delivery failed")


def get_candle(k_type, label):
    url = BASE + "/forex/kline?" + urllib.parse.urlencode({
        "region": REGION,
        "code": SYMBOL,
        "kType": str(k_type),
        "limit": "5"
    })

    result = get_json(url, {
        "accept": "application/json",
        "token": API_KEY
    })

    if result.get("code") != 0:
        raise RuntimeError(
            f"{label}: iTick error: {result.get('msg')}"
        )

    candles = result.get("data") or []

    if not candles:
        raise RuntimeError(
            f"{label}: No data for {SYMBOL}"
        )

    candle = max(candles, key=lambda x: int(x["t"]))
    stamp = datetime.fromtimestamp(
        int(candle["t"]) / 1000, tz=timezone.utc
    ).astimezone(TEHRAN)

    return (
        f"⏱ تایم‌فریم {label}\n"
        f"زمان: {stamp:%Y-%m-%d %H:%M}\n"
        f"Open: {float(candle['o']):.2f}\n"
        f"High: {float(candle['h']):.2f}\n"
        f"Low: {float(candle['l']):.2f}\n"
        f"Close: {float(candle['c']):.2f}"
    )


def main():
    if not TOKEN or not CHAT_ID or not API_KEY:
        raise RuntimeError("Missing GitHub Secrets")

    reports = [
        get_candle(4, "30 دقیقه"),
        get_candle(2, "5 دقیقه"),
        get_candle(1, "1 دقیقه")
    ]

    message = (
        "🟡 دیده‌بان طلا | آزمایش اتصال موفق\n"
        f"نماد: {SYMBOL}\n"
        "منبع داده: iTick\n\n"
        + "\n\n".join(reports)
        + "\n\nاین پیام فقط گزارش داده است، نه سیگنال معاملاتی."
    )

    send_telegram(message)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        try:
            send_telegram(
                "⚠️ خطا در دریافت اطلاعات طلا:\n"
                + str(error)[:800]
            )
        except Exception:
            raise
