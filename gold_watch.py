
import os
import io
import time
import math
import logging
import requests
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from datetime import datetime, timezone, timedelta


# =====================================================
# GOLD WATCH - 15m / 5m / 1m
# =====================================================

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"

EMA_PERIOD = 20

STRUCTURE_CANDLES = 6
MOMENTUM_MULTIPLIER = 1.5
MOMENTUM_LOOKBACK = 5

ATR_PERIOD = 14
SL_BUFFER_ATR = 0.30
MAX_STOP_ATR = 3.0

RETRY_ATTEMPTS = 3
REQUEST_TIMEOUT = (10, 30)
TELEGRAM_TIMEOUT = (15, 60)

MIN_CANDLES = 60

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

session = requests.Session()
session.headers.update({
    "User-Agent": "GoldMarketWatch/3.0"
})


# =====================================================
# NETWORK
# =====================================================

def request_with_retry(method, url, **kwargs):

    last_error = None

    for attempt in range(1, RETRY_ATTEMPTS + 1):

        try:
            response = session.request(
                method,
                url,
                **kwargs
            )

            response.raise_for_status()
            return response

        except requests.exceptions.RequestException as exc:

            last_error = exc

            logging.warning(
                "Request failed %s/%s: %s",
                attempt,
                RETRY_ATTEMPTS,
                exc
            )

            if attempt < RETRY_ATTEMPTS:
                time.sleep(attempt * 3)

    raise RuntimeError(
        f"Network failed: {last_error}"
    )


# =====================================================
# CANDLE DATA
# =====================================================

def get_bars(interval):

    url = f"{BASE}/{SYMBOL}/ohlc"

    response = request_with_retry(
        "GET",
        url,
        params={
            "interval": interval,
            "limit": 200
        },
        timeout=REQUEST_TIMEOUT
    )

    data = response.json()

    if not isinstance(data, dict):
        raise RuntimeError("Invalid BiQuote response")

    raw_bars = data.get("bars")

    if not isinstance(raw_bars, list):
        raise RuntimeError(
            f"Missing candles: {interval}"
        )

    bars = []

    for item in raw_bars:

        if not isinstance(item, dict):
            continue

        if item.get("isOpen", False):
            continue

        try:

            timestamp = datetime.fromisoformat(
                item["openTime"].replace(
                    "Z", "+00:00"
                )
            )

            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(
                    tzinfo=timezone.utc
                )

            candle = {
                "time": timestamp,
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"])
            }

            values = [
                candle["open"],
                candle["high"],
                candle["low"],
                candle["close"]
            ]

            if not all(math.isfinite(v) for v in values):
                continue

            if candle["high"] < max(values):
                continue

            if candle["low"] > min(values):
                continue

            bars.append(candle)

        except (KeyError, TypeError, ValueError):
            continue

    bars.sort(key=lambda x: x["time"])

    unique = {}

    for candle in bars:
        unique[candle["time"]] = candle

    bars = list(unique.values())

    if len(bars) < MIN_CANDLES:
        raise RuntimeError(
            f"Not enough candles for {interval}: {len(bars)}"
        )

    logging.info(
        "%s candles received: %s",
        interval,
        len(bars)
    )

    return bars


# =====================================================
# DATA FRESHNESS
# =====================================================

def fresh(bars, minutes, max_age_minutes):

    if not bars:
        return False

    last_close_time = (
        bars[-1]["time"]
        + timedelta(minutes=minutes)
    )

    age = datetime.now(timezone.utc) - last_close_time

    valid = (
        timedelta(seconds=0) <= age
        <= timedelta(minutes=max_age_minutes)
    )

    if not valid:
        logging.warning(
            "Stale data: %sm, age=%s",
            minutes,
            age
        )

    return valid


# =====================================================
# EMA
# =====================================================

def ema(values, period):

    if len(values) < period:
        raise ValueError("Not enough data for EMA")

    result = []

    alpha = 2 / (period + 1)

    value = sum(values[:period]) / period

    for index, price in enumerate(values):

        if index < period - 1:
            result.append(None)

        elif index == period - 1:
            result.append(value)

        else:
            value = (
                alpha * price
                + (1 - alpha) * value
            )

            result.append(value)

    return result


# =====================================================
# ATR
# =====================================================

def atr(bars, period=ATR_PERIOD):

    if len(bars) < period + 1:
        return 0

    ranges = []

    for index in range(1, len(bars)):

        current = bars[index]
        previous = bars[index - 1]

        tr = max(
            current["high"] - current["low"],
            abs(
                current["high"]
                - previous["close"]
            ),
            abs(
                current["low"]
                - previous["close"]
            )
        )

        ranges.append(tr)

    return sum(ranges[-period:]) / period


# =====================================================
# 15M MAIN TREND
# =====================================================

def main_trend_15m(bars):

    closes = [
        candle["close"]
        for candle in bars
    ]

    ema_values = ema(closes, EMA_PERIOD)

    last_close = closes[-1]
    last_ema = ema_values[-1]

    if last_close > last_ema:
        return "BUY"

    if last_close < last_ema:
        return "SELL"

    return None


# =====================================================
# 5M STRUCTURE CONFIRMATION
# =====================================================

def structure_check_5m(bars, direction):

    if len(bars) < STRUCTURE_CANDLES + 2:
        return False

    last = bars[-1]

    previous = bars[
        -(STRUCTURE_CANDLES + 1):-1
    ]

    if direction == "BUY":

        resistance = max(
            x["high"] for x in previous
        )

        return (
            last["close"] > resistance
            and last["close"] > last["open"]
        )

    support = min(
        x["low"] for x in previous
    )

    return (
        last["close"] < support
        and last["close"] < last["open"]
    )


# =====================================================
# 5M MOMENTUM
# =====================================================

def momentum_check_5m(bars, direction):

    if len(bars) < MOMENTUM_LOOKBACK + 2:
        return False

    last = bars[-1]

    previous = bars[
        -(MOMENTUM_LOOKBACK + 1):-1
    ]

    average_range = sum(
        x["high"] - x["low"]
        for x in previous
    ) / len(previous)

    last_range = last["high"] - last["low"]

    if average_range <= 0:
        return False

    if last_range < (
        average_range * MOMENTUM_MULTIPLIER
    ):
        return False

    if direction == "BUY":
        return last["close"] > last["open"]

    return last["close"] < last["open"]


# =====================================================
# 1M ENTRY CONFIRMATION
# =====================================================

def entry_check_1m(bars, direction):

    if len(bars) < 3:
        return False

    last = bars[-1]
    previous = bars[-2]

    if direction == "BUY":

        return (
            last["close"] > last["open"]
            and last["close"] > previous["high"]
        )

    return (
        last["close"] < last["open"]
        and last["close"] < previous["low"]
    )


# =====================================================
# STOP LOSS AND TARGETS
# =====================================================

def calculate_levels(bars, direction, entry):

    volatility = atr(bars)

    if volatility <= 0:
        return None

    recent = bars[-8:]

    buffer = volatility * SL_BUFFER_ATR

    if direction == "BUY":

        swing = min(
            x["low"] for x in recent
        )

        sl = swing - buffer
        risk = entry - sl

        if risk <= 0:
            return None

        if risk > volatility * MAX_STOP_ATR:
            logging.info(
                "BUY rejected: stop too wide"
            )
            return None

        tp1 = entry + risk
        tp2 = entry + risk * 2

    else:

        swing = max(
            x["high"] for x in recent
        )

        sl = swing + buffer
        risk = sl - entry

        if risk <= 0:
            return None

        if risk > volatility * MAX_STOP_ATR:
            logging.info(
                "SELL rejected: stop too wide"
            )
            return None

        tp1 = entry - risk
        tp2 = entry - risk * 2

    return {
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "risk": risk,
        "atr": volatility
    }


# =====================================================
# ANALYSIS
# =====================================================

def analyze():

    logging.info(
        "GOLD WATCH 15m / 5m / 1m STARTED"
    )

    b15 = get_bars("15m")
    b5 = get_bars("5m")
    b1 = get_bars("1m")

    if not fresh(b15, 15, 45):
        logging.warning("15m data stale")
        return None

    if not fresh(b5, 5, 15):
        logging.warning("5m data stale")
        return None

    if not fresh(b1, 1, 7):
        logging.warning("1m data stale")
        return None

    # 15m MAIN TREND

    trend = main_trend_15m(b15)

    logging.info(
        "15m MAIN TREND: %s",
        trend
    )

    if trend is None:
        logging.info("15m trend is neutral")
        return None

    # 5m STRUCTURE

    structure_ok = structure_check_5m(
        b5,
        trend
    )

    # 5m MOMENTUM

    momentum_ok = momentum_check_5m(
        b5,
        trend
    )

    logging.info(
        "5m confirmation: structure=%s momentum=%s",
        structure_ok,
        momentum_ok
    )

    if not structure_ok or not momentum_ok:
        logging.info(
            "5m confirmation failed"
        )
        return None

    # 1m ENTRY

    entry_ok = entry_check_1m(
        b1,
        trend
    )

    logging.info(
        "1m entry confirmation: %s",
        entry_ok
    )

    if not entry_ok:
        logging.info(
            "1m entry confirmation failed"
        )
        return None

    # PRICE AND RISK

    entry = b1[-1]["close"]

    levels = calculate_levels(
        b1,
        trend,
        entry
    )

    if not levels:
        logging.info(
            "Stop loss or ATR validation failed"
        )
        return None

    signal = {
        "direction": trend,
        "entry": entry,
        "zone_low": entry - levels["atr"] * 0.10,
        "zone_high": entry + levels["atr"] * 0.10,
        "sl": levels["sl"],
        "tp1": levels["tp1"],
        "tp2": levels["tp2"],
        "risk": levels["risk"],
        "atr": levels["atr"],
        "b15": b15,
        "b5": b5,
        "b1": b1
    }

    logging.info(
        "VALID GOLD SIGNAL: %s",
        trend
    )

    return signal


# =====================================================
# CHART
# =====================================================

def draw_chart(signal):

    fig, axes = plt.subplots(
        3,
        1,
        figsize=(14, 11)
    )

    datasets = [
        (signal["b15"], "15 MIN - MAIN TREND"),
        (signal["b5"], "5 MIN - CONFIRMATION"),
        (signal["b1"], "1 MIN - ENTRY")
    ]

    try:

        for ax, (bars, title) in zip(
            axes,
            datasets
        ):

            bars = bars[-65:]

            ax.set_title(
                title,
                fontsize=10,
                loc="left"
            )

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

                bottom = min(
                    bar["open"],
                    bar["close"]
                )

                height = max(
                    abs(
                        bar["close"] - bar["open"]
                    ),
                    0.01
                )

                ax.add_patch(
                    Rectangle(
                        (index - 0.3, bottom),
                        0.6,
                        height,
                        facecolor=color,
                        edgecolor=color
                    )
                )

            ax.set_xlim(
                -1,
                len(bars) + 2
            )

        ax = axes[-1]

        levels = [
            ("Entry", signal["entry"], "blue"),
            ("SL", signal["sl"], "red"),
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
            f"XAUUSD | {signal['direction']}",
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

        image.seek(0)

        return image

    finally:
        plt.close(fig)


# =====================================================
# TELEGRAM
# =====================================================

def telegram_send_message(message):

    url = (
        f"https://api.telegram.org/"
        f"bot{TOKEN}/sendMessage"
    )

    response = request_with_retry(
        "POST",
        url,
        data={
            "chat_id": CHAT_ID,
            "text": message
        },
        timeout=TELEGRAM_TIMEOUT
    )

    if not response.json().get("ok"):
        raise RuntimeError(
            "Telegram message rejected"
        )


def send_signal(signal):

    caption = (
        f"🟡 GOLD WATCH | {signal['direction']}\n"
        f"Symbol: XAUUSD\n"
        f"Score: 100/100\n\n"

        f"Entry zone: "
        f"{signal['zone_low']:.2f} - "
        f"{signal['zone_high']:.2f}\n"

        f"Entry: {signal['entry']:.2f}\n"
        f"Stop Loss: {signal['sl']:.2f}\n"
        f"TP1: {signal['tp1']:.2f}\n"
        f"TP2: {signal['tp2']:.2f}\n\n"

        f"ATR: {signal['atr']:.2f}\n"
        f"Risk: {signal['risk']:.2f}\n\n"

        "15m: Main trend EMA20 confirmed\n"
        "5m: 6-candle structure confirmed\n"
        "5m: Momentum >= 1.5x previous 5 candles\n"
        "1m: Entry candle confirmed\n\n"

        "⚠️ Experimental market analysis. "
        "Not a guaranteed trading signal."
    )

    image = draw_chart(signal)

    url = (
        f"https://api.telegram.org/"
        f"bot{TOKEN}/sendPhoto"
    )

    try:

        last_error = None

        for attempt in range(
            1,
            RETRY_ATTEMPTS + 1
        ):

            try:

                image.seek(0)

                response = session.post(
                    url,
                    data={
                        "chat_id": CHAT_ID,
                        "caption": caption
                    },
                    files={
                        "photo": (
                            "gold_chart.png",
                            image,
                            "image/png"
                        )
                    },
                    timeout=TELEGRAM_TIMEOUT
                )

                response.raise_for_status()

                if not response.json().get("ok"):
                    raise RuntimeError(
                        "Telegram rejected chart"
                    )

                logging.info(
                    "Telegram signal sent successfully"
                )

                return

            except (
                requests.exceptions.RequestException,
                ValueError,
                RuntimeError
            ) as exc:

                last_error = exc

                logging.warning(
                    "Telegram attempt %s failed: %s",
                    attempt,
                    exc
                )

                if attempt < RETRY_ATTEMPTS:
                    time.sleep(attempt * 3)

        raise RuntimeError(
            f"Telegram delivery failed: {last_error}"
        )

    finally:
        image.close()


# =====================================================
# ERROR ALERT
# =====================================================

def send_error_alert(error):

    if not TOKEN or not CHAT_ID:
        return

    try:

        telegram_send_message(
            "⚠️ GOLD WATCH ERROR\n"
            f"{str(error)[:700]}"
        )

    except Exception as exc:

        logging.error(
            "Error alert failed: %s",
            exc
        )


# =====================================================
# MAIN
# =====================================================

def main():

    if not TOKEN or not CHAT_ID:
        raise RuntimeError(
            "Telegram secrets missing"
        )

    logging.info(
        "GOLD WATCH 15m / 5m / 1m"
    )

    signal = analyze()

    if signal is None:

        logging.info(
            "No valid setup. No signal sent."
        )

        return

    send_signal(signal)

    logging.info(
        "GOLD WATCH FINISHED SUCCESSFULLY"
    )


if __name__ == "__main__":

    try:
        main()

    except Exception as exc:

        logging.exception(
            "GOLD WATCH FAILED"
        )

        send_error_alert(
            f"{type(exc).__name__}: {exc}"
        )

        raise

    finally:
        session.close()
