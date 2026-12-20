import os
import requests
from datetime import datetime, timezone

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE_URL = "https://data-api.binance.vision/api/v3/klines"
SYMBOL = "BTCUSDT"
MIN_SCORE = 86

TIMEFRAMES = {
    "1h": "روند اصلی",
    "30m": "ساختار بازار",
    "15m": "تأیید ورود"
}


def get_candles(interval):
    response = requests.get(
        BASE_URL,
        params={
            "symbol": SYMBOL,
            "interval": interval,
            "limit": 200
        },
        timeout=30
    )
    response.raise_for_status()

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    data = response.json()

    # فقط کندل‌های بسته‌شده
    candles = [c for c in data if int(c[6]) < now_ms]

    if len(candles) < 60:
        raise RuntimeError(f"کندل کافی برای {interval} دریافت نشد")

    return [
        {
            "time": int(c[0]),
            "open": float(c[1]),
            "high": float(c[2]),
            "low": float(c[3]),
            "close": float(c[4]),
            "close_time": int(c[6])
        }
        for c in candles
    ]


def ema(values, period):
    alpha = 2 / (period + 1)
    result = [None] * (period - 1)

    value = sum(values[:period]) / period
    result.append(value)

    for price in values[period:]:
        value = alpha * price + (1 - alpha) * value
        result.append(value)

    return result


def analyze():
    h1 = get_candles("1h")
    m30 = get_candles("30m")
    m15 = get_candles("15m")

    # بررسی تازگی آخرین کندل بسته‌شده
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    for candles, interval in [
        (h1, 60),
        (m30, 30),
        (m15, 15)
    ]:
        age = now_ms - candles[-1]["close_time"]
        if age > interval * 4 * 60 * 1000:
            print(f"داده {interval} دقیقه‌ای قدیمی است")
            return None

    close_h1 = [c["close"] for c in h1]
    close_m30 = [c["close"] for c in m30]

    ema20_h1 = ema(close_h1, 20)
    ema50_h1 = ema(close_h1, 50)

    ema20_m30 = ema(close_m30, 20)
    ema50_m30 = ema(close_m30, 50)

    bullish_trend = (
        ema20_h1[-1] > ema50_h1[-1]
        and close_h1[-1] > ema20_h1[-1]
    )

    bearish_trend = (
        ema20_h1[-1] < ema50_h1[-1]
        and close_h1[-1] < ema20_h1[-1]
    )

    bullish_structure = ema20_m30[-1] > ema50_m30[-1]
    bearish_structure = ema20_m30[-1] < ema50_m30[-1]

    previous = m30[-21:-1]
    resistance = max(c["high"] for c in previous)
    support = min(c["low"] for c in previous)

    last30 = m30[-1]

    buy_break = (
        last30["close"] > resistance
        and last30["close"] > last30["open"]
    )

    sell_break = (
        last30["close"] < support
        and last30["close"] < last30["open"]
    )

    last15 = m15[-1]
    previous15 = m15[-2]

    buy_confirm = (
        last15["close"] > last15["open"]
        and last15["close"] > previous15["high"]
    )

    sell_confirm = (
        last15["close"] < last15["open"]
        and last15["close"] < previous15["low"]
    )

    direction = None

    if (
        bullish_trend
        and bullish_structure
        and buy_break
        and buy_confirm
    ):
        direction = "BUY"

    elif (
        bearish_trend
        and bearish_structure
        and sell_break
        and sell_confirm
    ):
        direction = "SELL"

    if direction is None:
        print("فعلاً ستاپ معتبر بیت‌کوین وجود ندارد.")
        return None

    # امتیاز 100 فقط در صورت تأیید تمام شروط
    score = 100

    if score < MIN_SCORE:
        return None

    entry = last15["close"]

    true_ranges = []
    for i in range(1, len(m15)):
        current = m15[i]
        previous_close = m15[i - 1]["close"]

        true_ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous_close),
            abs(current["low"] - previous_close)
        ))

    atr = sum(true_ranges[-14:]) / 14

    if atr <= 0:
        return None

    if direction == "BUY":
        swing = min(c["low"] for c in m15[-8:])
        sl = min(swing, entry - 1.5 * atr)
        risk = entry - sl
        tp1 = entry + risk
        tp2 = entry + 2 * risk

    else:
        swing = max(c["high"] for c in m15[-8:])
        sl = max(swing, entry + 1.5 * atr)
        risk = sl - entry
        tp1 = entry - risk
        tp2 = entry - 2 * risk

    if risk <= 0:
        return None

    zone = atr * 0.15

    return {
        "direction": direction,
        "score": score,
        "entry": entry,
        "zone_low": entry - zone,
        "zone_high": entry + zone,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2
    }


def send_alert(signal):
    message = (
        "₿ دیده‌بان بیت‌کوین\n\n"
        f"نماد: {SYMBOL}\n"
        f"جهت: {signal['direction']}\n"
        f"امتیاز: {signal['score']}/100\n\n"
        f"محدوده ورود: {signal['zone_low']:.2f}"
        f" تا {signal['zone_high']:.2f}\n"
        f"تأیید ورود: {signal['entry']:.2f}\n"
        f"حد ضرر: {signal['sl']:.2f}\n"
        f"هدف اول: {signal['tp1']:.2f}\n"
        f"هدف دوم: {signal['tp2']:.2f}\n\n"
        "۱ ساعت: روند اصلی\n"
        "۳۰ دقیقه: شکست ساختار\n"
        "۱۵ دقیقه: تأیید ورود\n\n"
        "⚠️ هشدار آزمایشی؛ قبل از معامله بررسی شود."
    )

    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={
            "chat_id": CHAT_ID,
            "text": message
        },
        timeout=30
    )

    response.raise_for_status()

    if not response.json().get("ok"):
        raise RuntimeError("ارسال پیام تلگرام ناموفق بود")


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("تنظیمات اتصال تلگرام موجود نیست")

    signal = analyze()

    if signal:
        send_alert(signal)
        print("هشدار بیت‌کوین ارسال شد.")


if __name__ == "__main__":
    main()
