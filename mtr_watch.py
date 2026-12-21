import os
import requests
from datetime import datetime, timezone, timedelta

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"


def get_bars():
    r = requests.get(
        f"{BASE}/{SYMBOL}/ohlc",
        params={"interval": "1m", "limit": 200},
        timeout=30
    )
    r.raise_for_status()
    bars = r.json().get("bars", [])
    bars = [b for b in bars if not b.get("isOpen", False)]
    bars.sort(key=lambda x: x["openTime"])

    if len(bars) < 80:
        raise RuntimeError("Not enough 1m candles")

    for b in bars:
        b["time"] = datetime.fromisoformat(
            b["openTime"].replace("Z", "+00:00")
        )
        for k in ("open", "high", "low", "close"):
            b[k] = float(b[k])

    return bars


def pivots(bars, kind):
    key = "high" if kind == "high" else "low"
    result = []

    for i in range(2, len(bars) - 2):
        value = bars[i][key]
        window = [b[key] for b in bars[i-2:i+3]]

        if value == max(window) and window.count(value) == 1:
            result.append((i, value))

        if value == min(window) and window.count(value) == 1:
            if kind == "low":
                result.append((i, value))

    return result


def find_signal(bars):
    highs = pivots(bars, "high")
    lows = pivots(bars, "low")

    if len(highs) < 2 or len(lows) < 2:
        return None

    last = bars[-1]
    previous = bars[-2]

    # Bullish MTR: lower highs/lower lows, break, higher low, confirmation
    for h1, h2 in zip(highs[-5:-1], highs[-4:]):
        if h2[1] >= h1[1]:
            continue

        old_lows = [p for p in lows if p[0] < h2[0]]
        if len(old_lows) < 2 or old_lows[-1][1] >= old_lows[-2][1]:
            continue

        breaks = [
            i for i in range(h2[0] + 1, len(bars) - 2)
            if bars[i]["close"] > h2[1]
        ]
        if not breaks:
            continue

        breakout = breaks[-1]
        if len(bars) - breakout > 18:
            continue

        pullbacks = [
            p for p in lows if breakout < p[0] < len(bars) - 2
        ]
        if not pullbacks:
            continue

        pullback = pullbacks[-1]

        if pullback[1] <= old_lows[-1][1]:
            continue

        if last["close"] > last["open"] and last["close"] > previous["high"]:
            entry = last["close"]
            sl = pullback[1] - 0.05
            risk = entry - sl

            if risk > 0:
                return {
                    "side": "BUY",
                    "entry": entry,
                    "sl": sl,
                    "tp1": entry + risk,
                    "tp2": entry + 2 * risk
                }

    # Bearish MTR: higher highs/higher lows, break, lower high, confirmation
    for l1, l2 in zip(lows[-5:-1], lows[-4:]):
        if l2[1] <= l1[1]:
            continue

        old_highs = [p for p in highs if p[0] < l2[0]]
        if len(old_highs) < 2 or old_highs[-1][1] <= old_highs[-2][1]:
            continue

        breaks = [
            i for i in range(l2[0] + 1, len(bars) - 2)
            if bars[i]["close"] < l2[1]
        ]
        if not breaks:
            continue

        breakdown = breaks[-1]
        if len(bars) - breakdown > 18:
            continue

        pullbacks = [
            p for p in highs if breakdown < p[0] < len(bars) - 2
        ]
        if not pullbacks:
            continue

        pullback = pullbacks[-1]

        if pullback[1] >= old_highs[-1][1]:
            continue

        if last["close"] < last["open"] and last["close"] < previous["low"]:
            entry = last["close"]
            sl = pullback[1] + 0.05
            risk = sl - entry

            if risk > 0:
                return {
                    "side": "SELL",
                    "entry": entry,
                    "sl": sl,
                    "tp1": entry - risk,
                    "tp2": entry - 2 * risk
                }

    return None


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram secrets missing")

    bars = get_bars()

    last_time = bars[-1]["time"]
    age = datetime.now(timezone.utc) - (
        last_time + timedelta(minutes=1)
    )

    if age < timedelta(0) or age > timedelta(minutes=4):
        print("Stale 1m data")
        return

    signal = find_signal(bars)

    if not signal:
        print("No confirmed MTR setup")
        return

    message = (
        f"🟡 XAUUSD | MTR {signal['side']} | 1m\n"
        f"Entry: {signal['entry']:.2f}\n"
        f"SL: {signal['sl']:.2f}\n"
        f"TP1: {signal['tp1']:.2f}\n"
        f"TP2: {signal['tp2']:.2f}\n"
        "Major Trend Reversal - Experimental Alert"
    )

    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        json={"chat_id": CHAT_ID, "text": message},
        timeout=30
    )

    response.raise_for_status()

    if not response.json().get("ok"):
        raise RuntimeError("Telegram send failed")

    print("MTR alert sent")


if __name__ == "__main__":
    main()
