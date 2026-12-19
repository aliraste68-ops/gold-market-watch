
import os
import io
import requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Rectangle
from datetime import datetime, timezone, timedelta

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"
MIN_SCORE = 86


def get_bars(interval):
    url = f"{BASE}/{SYMBOL}/ohlc"
    r = requests.get(
        url,
        params={"interval": interval, "limit": 200},
        timeout=30
    )
    r.raise_for_status()
    data = r.json()
    bars = data.get("bars", [])

    bars = [b for b in bars if not b.get("isOpen", False)]
    bars.sort(key=lambda x: x["openTime"])

    if len(bars) < 60:
        raise RuntimeError(f"Not enough candles: {interval}")

    for b in bars:
        b["time"] = datetime.fromisoformat(
            b["openTime"].replace("Z", "+00:00")
        )
        for k in ("open", "high", "low", "close"):
            b[k] = float(b[k])

    return bars


def ema(values, period):
    result = []
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period

    for i, price in enumerate(values):
        if i < period - 1:
            result.append(None)
        elif i == period - 1:
            result.append(value)
        else:
            value = alpha * price + (1 - alpha) * value
            result.append(value)

    return result


def atr(bars, period=14):
    trs = []

    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]

        trs.append(max(
            h - l,
            abs(h - pc),
            abs(l - pc)
        ))

    return sum(trs[-period:]) / period


def fresh(bars, minutes):
    last = bars[-1]["time"]
    now = datetime.now(timezone.utc)
    age = now - (last + timedelta(minutes=minutes))
    return timedelta(seconds=0) <= age <= timedelta(minutes=minutes * 4)


def analyze():
    b30 = get_bars("30m")
    b5 = get_bars("5m")
    b1 = get_bars("1m")

    if not fresh(b30, 30):
        return None

    if not fresh(b5, 5) or not fresh(b1, 1):
        return None

    c30 = [b["close"] for b in b30]
    c5 = [b["close"] for b in b5]

    e30_20 = ema(c30, 20)
    e30_50 = ema(c30, 50)
    e5_20 = ema(c5, 20)
    e5_50 = ema(c5, 50)

    up30 = (
        e30_20[-1] > e30_50[-1]
        and c30[-1] > e30_20[-1]
    )

    down30 = (
        e30_20[-1] < e30_50[-1]
        and c30[-1] < e30_20[-1]
    )

    up5 = e5_20[-1] > e5_50[-1]
    down5 = e5_20[-1] < e5_50[-1]

    last5 = b5[-1]
    previous5 = b5[-21:-1]

    resistance = max(b["high"] for b in previous5)
    support = min(b["low"] for b in previous5)

    buy_break = (
        last5["close"] > resistance
        and last5["close"] > last5["open"]
    )

    sell_break = (
        last5["close"] < support
        and last5["close"] < last5["open"]
    )

    last1 = b1[-1]
    prev1 = b1[-2]

    buy_confirm = (
        last1["close"] > last1["open"]
        and last1["close"] > prev1["high"]
    )

    sell_confirm = (
        last1["close"] < last1["open"]
        and last1["close"] < prev1["low"]
    )

    direction = None
    score = 0

    if up30 and up5 and buy_break and buy_confirm:
        direction = "BUY"
        score = 100

    elif down30 and down5 and sell_break and sell_confirm:
        direction = "SELL"
        score = 100

    if direction is None or score < MIN_SCORE:
        return None

    volatility = atr(b1)

    if volatility <= 0:
        return None

    entry = last1["close"]

    if direction == "BUY":
        swing = min(b["low"] for b in b1[-8:])
        sl = min(swing, entry - volatility * 1.5)
        risk = entry - sl
        tp1 = entry + risk
        tp2 = entry + risk * 2

    else:
        swing = max(b["high"] for b in b1[-8:])
        sl = max(swing, entry + volatility * 1.5)
        risk = sl - entry
        tp1 = entry - risk
        tp2 = entry - risk * 2

    if risk <= 0:
        return None

    zone = volatility * 0.15

    return {
        "direction": direction,
        "score": score,
        "entry": entry,
        "zone_low": entry - zone,
        "zone_high": entry + zone,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "b30": b30,
        "b5": b5,
        "b1": b1,
        "risk": risk
    }


def draw_chart(signal):
    fig, axes = plt.subplots(
        3, 1, figsize=(14, 11),
        gridspec_kw={"height_ratios": [1, 1, 1.3]}
    )

    datasets = [
        (signal["b30"], "30 MIN - MAIN TREND"),
        (signal["b5"], "5 MIN - BREAKOUT"),
        (signal["b1"], "1 MIN - ENTRY CONFIRMATION")
    ]

    for ax, (bars, title) in zip(axes, datasets):
        bars = bars[-65:]
        ax.set_title(title, fontsize=11, loc="left")
        ax.grid(True, alpha=0.25)

        for i, b in enumerate(bars):
            color = "green" if b["close"] >= b["open"] else "red"

            ax.vlines(
                i, b["low"], b["high"],
                color=color, linewidth=1
            )

            bottom = min(b["open"], b["close"])
            height = max(abs(b["close"] - b["open"]), 0.01)

            ax.add_patch(Rectangle(
                (i - 0.3, bottom),
                0.6, height,
                facecolor=color,
                edgecolor=color
            ))

        ax.set_xlim(-1, len(bars) + 2)
        ax.xaxis.set_major_locator(plt.MaxNLocator(8))

    ax = axes[2]

    levels = [
        ("Entry", signal["entry"], "blue"),
        ("Stop Loss", signal["sl"], "red"),
        ("TP1", signal["tp1"], "green"),
        ("TP2", signal["tp2"], "darkgreen")
    ]

    for name, price, color in levels:
        ax.axhline(price, color=color, linestyle="--")
        ax.text(
            1.01, price, f"{name}: {price:.2f}",
            transform=ax.get_yaxis_transform(),
            color=color, fontsize=9
        )

    ax.axhspan(
        signal["zone_low"],
        signal["zone_high"],
        alpha=0.15,
        color="blue"
    )

    fig.suptitle(
        f"XAUUSD | {signal['direction']} | Score {signal['score']}",
        fontsize=15
    )

    plt.tight_layout()

    image = io.BytesIO()
    fig.savefig(image, format="png", dpi=130, bbox_inches="tight")
    plt.close(fig)
    image.seek(0)

    return image


def send_signal(signal):
    caption = (
        f"🟡 GOLD WATCH | {signal['direction']}\n"
        f"Symbol: XAUUSD\n"
        f"Score: {signal['score']}/100\n\n"
        f"Entry zone: {signal['zone_low']:.2f}"
        f" - {signal['zone_high']:.2f}\n"
        f"Entry confirmation: {signal['entry']:.2f}\n"
        f"Stop Loss: {signal['sl']:.2f}\n"
        f"TP1: {signal['tp1']:.2f}\n"
        f"TP2: {signal['tp2']:.2f}\n\n"
        "30m: Main trend confirmed\n"
        "5m: Breakout confirmed\n"
        "1m: Entry candle confirmed\n\n"
        "⚠️ Experimental analysis - verify before trading."
    )

    image = draw_chart(signal)

    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
        data={
            "chat_id": CHAT_ID,
            "caption": caption
        },
        files={
            "photo": ("gold_chart.png", image, "image/png")
        },
        timeout=60
    )

    response.raise_for_status()

    if not response.json().get("ok"):
        raise RuntimeError("Telegram image delivery failed")


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram secrets are missing")

    signal = analyze()

    if signal is None:
        print("No valid fresh setup above score threshold.")
        return

    send_signal(signal)
    print("Signal and chart sent successfully.")


if __name__ == "__main__":
    main()
