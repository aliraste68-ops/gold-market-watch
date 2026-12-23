
import os
import io
import requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from datetime import datetime, timezone, timedelta

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"
MIN_SCORE = 86
MOMENTUM_MULTIPLIER = 3.0


def get_bars(interval):
    url = f"{BASE}/{SYMBOL}/ohlc"
    response = requests.get(
        url,
        params={"interval": interval, "limit": 200},
        timeout=30
    )
    response.raise_for_status()
    data = response.json()
    bars = data.get("bars", [])

    bars = [bar for bar in bars if not bar.get("isOpen", False)]
    bars.sort(key=lambda bar: bar["openTime"])

    if len(bars) < 60:
        raise RuntimeError(f"Not enough candles: {interval}")

    for bar in bars:
        bar["time"] = datetime.fromisoformat(
            bar["openTime"].replace("Z", "+00:00")
        )
        for key in ("open", "high", "low", "close"):
            bar[key] = float(bar[key])

    return bars


def ema(values, period):
    result = []
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period

    for index, price in enumerate(values):
        if index < period - 1:
            result.append(None)
        elif index == period - 1:
            result.append(value)
        else:
            value = alpha * price + (1 - alpha) * value
            result.append(value)

    return result


def atr(bars, period=14):
    if len(bars) < period + 1:
        return 0

    true_ranges = []
    for index in range(1, len(bars)):
        high = bars[index]["high"]
        low = bars[index]["low"]
        previous_close = bars[index - 1]["close"]

        true_ranges.append(max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close)
        ))

    return sum(true_ranges[-period:]) / period


def fresh(bars, minutes):
    last_close_time = bars[-1]["time"] + timedelta(minutes=minutes)
    age = datetime.now(timezone.utc) - last_close_time

    return (
        timedelta(seconds=0) <= age
        <= timedelta(minutes=minutes * 4)
    )


def momentum_check(bars):
    last = bars[-1]
    previous_five = bars[-6:-1]

    if len(previous_five) != 5:
        return None

    average_range = sum(
        bar["high"] - bar["low"]
        for bar in previous_five
    ) / 5

    last_range = last["high"] - last["low"]

    if average_range <= 0:
        return None

    if last_range < average_range * MOMENTUM_MULTIPLIER:
        return None

    if last["close"] > last["open"]:
        return "BUY"

    if last["close"] < last["open"]:
        return "SELL"

    return None


def analyze():
    b30 = get_bars("30m")
    b15 = get_bars("15m")
    b5 = get_bars("5m")
    b1 = get_bars("1m")

    if not fresh(b30, 30):
        return None

    if (
        not fresh(b15, 15)
        or not fresh(b5, 5)
        or not fresh(b1, 1)
    ):
        return None

    close30 = [bar["close"] for bar in b30]

    ema30_20 = ema(close30, 20)
    ema30_50 = ema(close30, 50)

    up30 = (
        ema30_20[-1] > ema30_50[-1]
        and close30[-1] > ema30_20[-1]
    )

    down30 = (
        ema30_20[-1] < ema30_50[-1]
        and close30[-1] < ema30_20[-1]
    )

    # 15m structure breakout
    last15 = b15[-1]
    previous15 = b15[-21:-1]

    resistance15 = max(
        bar["high"] for bar in previous15
    )

    support15 = min(
        bar["low"] for bar in previous15
    )

    buy_structure = (
        last15["close"] > resistance15
        and last15["close"] > last15["open"]
    )

    sell_structure = (
        last15["close"] < support15
        and last15["close"] < last15["open"]
    )

    # 5m momentum: 3x average of previous 5 candles
    momentum_direction = momentum_check(b5)

    # 1m final entry confirmation
    last1 = b1[-1]
    previous1 = b1[-2]

    buy_entry = (
        last1["close"] > last1["open"]
        and last1["close"] > previous1["high"]
    )

    sell_entry = (
        last1["close"] < last1["open"]
        and last1["close"] < previous1["low"]
    )

    direction = None

    if (
        up30
        and buy_structure
        and momentum_direction == "BUY"
        and buy_entry
    ):
        direction = "BUY"

    elif (
        down30
        and sell_structure
        and momentum_direction == "SELL"
        and sell_entry
    ):
        direction = "SELL"

    if direction is None:
        return None

    volatility = atr(b1)

    if volatility <= 0:
        return None

    entry = last1["close"]

    # Structural stop loss
    recent = b1[-8:]
    buffer = volatility * 0.3

    if direction == "BUY":
        swing = min(bar["low"] for bar in recent)
        sl = swing - buffer
        risk = entry - sl

        if risk <= 0 or risk > volatility * 3:
            return None

        tp1 = entry + risk
        tp2 = entry + risk * 2

    else:
        swing = max(bar["high"] for bar in recent)
        sl = swing + buffer
        risk = sl - entry

        if risk <= 0 or risk > volatility * 3:
            return None

        tp1 = entry - risk
        tp2 = entry - risk * 2

    zone = volatility * 0.10

    return {
        "direction": direction,
        "score": 100,
        "entry": entry,
        "zone_low": entry - zone,
        "zone_high": entry + zone,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "b30": b30,
        "b15": b15,
        "b5": b5,
        "b1": b1,
        "risk": risk
    }


def draw_chart(signal):
    fig, axes = plt.subplots(
        4, 1,
        figsize=(14, 13),
        gridspec_kw={"height_ratios": [1, 1, 1, 1.2]}
    )

    datasets = [
        (signal["b30"], "30 MIN - MAIN TREND"),
        (signal["b15"], "15 MIN - STRUCTURE BREAKOUT"),
        (signal["b5"], "5 MIN - 3X MOMENTUM"),
        (signal["b1"], "1 MIN - ENTRY CONFIRMATION")
    ]

    for ax, (bars, title) in zip(axes, datasets):
        bars = bars[-65:]
        ax.set_title(title, fontsize=10, loc="left")
        ax.grid(True, alpha=0.25)

        for index, bar in enumerate(bars):
            color = (
                "green"
                if bar["close"] >= bar["open"]
                else "red"
            )

            ax.vlines(
                index,
                bar["low"],
                bar["high"],
                color=color,
                linewidth=1
            )

            bottom = min(bar["open"], bar["close"])
            height = max(
                abs(bar["close"] - bar["open"]),
                0.01
            )

            ax.add_patch(Rectangle(
                (index - 0.3, bottom),
                0.6,
                height,
                facecolor=color,
                edgecolor=color
            ))

        ax.set_xlim(-1, len(bars) + 2)
        ax.xaxis.set_major_locator(
            plt.MaxNLocator(8)
        )

    ax = axes[3]

    levels = [
        ("Entry", signal["entry"], "blue"),
        ("Stop Loss", signal["sl"], "red"),
        ("TP1", signal["tp1"], "green"),
        ("TP2", signal["tp2"], "darkgreen")
    ]

    for name, price, color in levels:
        ax.axhline(
            price,
            color=color,
            linestyle="--"
        )

        ax.text(
            1.01,
            price,
            f"{name}: {price:.2f}",
            transform=ax.get_yaxis_transform(),
            color=color,
            fontsize=8
        )

    ax.axhspan(
        signal["zone_low"],
        signal["zone_high"],
        alpha=0.15,
        color="blue"
    )

    fig.suptitle(
        f"XAUUSD | {signal['direction']} | Score {signal['score']}",
        fontsize=14
    )

    plt.tight_layout()

    image = io.BytesIO()

    fig.savefig(
        image,
        format="png",
        dpi=130,
        bbox_inches="tight"
    )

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
        "15m: Structure breakout confirmed\n"
        "5m: Momentum >= 3x average of previous 5 candles\n"
        "1m: Final entry confirmation\n\n"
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
        raise RuntimeError(
            "Telegram image delivery failed"
        )


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError(
            "Telegram secrets are missing"
        )

    signal = analyze()

    if signal is None:
        print(
            "No valid fresh setup above score threshold."
        )
        return

    send_signal(signal)

    print(
        "Signal and chart sent successfully."
    )


if __name__ == "__main__":
    main()
