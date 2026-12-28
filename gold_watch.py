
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


# =========================================================
# CONFIGURATION
# =========================================================

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"

MOMENTUM_MULTIPLIER = 3.0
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
    "User-Agent": "GoldMarketWatch/2.0"
})


# =========================================================
# NETWORK RETRY
# =========================================================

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
                "Request failed (%s/%s): %s",
                attempt,
                RETRY_ATTEMPTS,
                exc
            )

            if attempt < RETRY_ATTEMPTS:
                time.sleep(attempt * 3)

    raise RuntimeError(
        f"Network request failed after {RETRY_ATTEMPTS} attempts: {last_error}"
    )


# =========================================================
# CANDLE DATA
# =========================================================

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

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"BiQuote returned invalid JSON for {interval}"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError("Invalid BiQuote response format")

    raw_bars = data.get("bars")

    if not isinstance(raw_bars, list):
        raise RuntimeError(
            f"Missing candle list for {interval}"
        )

    bars = []

    for item in raw_bars:

        if not isinstance(item, dict):
            continue

        if item.get("isOpen", False):
            continue

        try:
            timestamp = datetime.fromisoformat(
                item["openTime"].replace("Z", "+00:00")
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
                raise ValueError("Non-finite price")

            if candle["high"] < max(values):
                raise ValueError("Invalid candle high")

            if candle["low"] > min(values):
                raise ValueError("Invalid candle low")

            bars.append(candle)

        except (KeyError, TypeError, ValueError) as exc:

            raise RuntimeError(
                f"Invalid candle in {interval}: {exc}"
            ) from exc

    bars.sort(key=lambda x: x["time"])

    unique = {}

    for candle in bars:
        unique[candle["time"]] = candle

    bars = list(unique.values())

    if len(bars) < MIN_CANDLES:
        raise RuntimeError(
            f"Not enough valid candles for {interval}: {len(bars)}"
        )

    logging.info(
        "%s candles received successfully: %s",
        interval,
        len(bars)
    )

    return bars


# =========================================================
# DATA FRESHNESS
# =========================================================

def fresh(bars, minutes):

    if not bars:
        return False

    last_close_time = (
        bars[-1]["time"] + timedelta(minutes=minutes)
    )

    now = datetime.now(timezone.utc)

    age = now - last_close_time

    valid = (
        timedelta(seconds=0)
        <= age
        <= timedelta(minutes=minutes * 4)
    )

    if not valid:
        logging.warning(
            "Stale candle detected: timeframe=%s age=%s",
            minutes,
            age
        )

    return valid


# =========================================================
# INDICATORS
# =========================================================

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


def atr(bars, period=14):

    if len(bars) < period + 1:
        return 0

    true_ranges = []

    for index in range(1, len(bars)):

        high = bars[index]["high"]
        low = bars[index]["low"]

        previous_close = bars[index - 1]["close"]

        tr = max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close)
        )

        true_ranges.append(tr)

    return sum(true_ranges[-period:]) / period


# =========================================================
# 5 MINUTE MOMENTUM
# =========================================================

def momentum_check(bars):

    if len(bars) < 6:
        return None

    last = bars[-1]

    previous_five = bars[-6:-1]

    average_range = sum(
        bar["high"] - bar["low"]
        for bar in previous_five
    ) / 5

    last_range = last["high"] - last["low"]

    if average_range <= 0:
        return None

    if last_range < (
        average_range * MOMENTUM_MULTIPLIER
    ):
        return None

    if last["close"] > last["open"]:
        return "BUY"

    if last["close"] < last["open"]:
        return "SELL"

    return None


# =========================================================
# MARKET ANALYSIS
# =========================================================

def analyze():

    logging.info("Starting gold market analysis")

    b30 = get_bars("30m")
    b15 = get_bars("15m")
    b5 = get_bars("5m")
    b1 = get_bars("1m")

    if not fresh(b30, 30):
        logging.warning("30m data is stale")
        return None

    if not fresh(b15, 15):
        logging.warning("15m data is stale")
        return None

    if not fresh(b5, 5):
        logging.warning("5m data is stale")
        return None

    if not fresh(b1, 1):
        logging.warning("1m data is stale")
        return None

    # -----------------------------------------------------
    # 30m MAIN TREND - EMA20 ONLY
    # -----------------------------------------------------

    close30 = [
        bar["close"] for bar in b30
    ]

    ema20 = ema(close30, 20)

    up30 = close30[-1] > ema20[-1]
    down30 = close30[-1] < ema20[-1]

    logging.info(
        "30m EMA20 trend: BUY=%s SELL=%s",
        up30,
        down30
    )
    # -----------------------------------------------------
    # 5m STRUCTURE BREAKOUT - PREVIOUS 12 CANDLES
    # -----------------------------------------------------

    last5 = b5[-1]

    previous5 = b5[-13:-1]

    if len(previous5) != 12:
        logging.warning("Not enough candles for 5m structure")
        return None

    resistance5 = max(
        bar["high"] for bar in previous5
    )

    support5 = min(
        bar["low"] for bar in previous5
    )

    buy_structure = (
        last5["close"] > resistance5
        and last5["close"] > last5["open"]
    )

    sell_structure = (
        last5["close"] < support5
        and last5["close"] < last5["open"]
    )

    # -----------------------------------------------------
    # 5m MOMENTUM
    # -----------------------------------------------------

    momentum_direction = momentum_check(b5)

    # -----------------------------------------------------
    # 1m ENTRY CONFIRMATION
    # -----------------------------------------------------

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

    # -----------------------------------------------------
    # FINAL DIRECTION
    # -----------------------------------------------------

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

        logging.info(
            "No valid setup | EMA20 trend=%s | "
            "15m BUY=%s SELL=%s | Momentum=%s | "
            "1m BUY=%s SELL=%s",
            "BUY" if up30 else "SELL" if down30 else "NEUTRAL",
            buy_structure,
            sell_structure,
            momentum_direction,
            buy_entry,
            sell_entry
        )

        return None

    # -----------------------------------------------------
    # STOP LOSS AND TARGETS
    # -----------------------------------------------------

    volatility = atr(b1)

    if volatility <= 0:
        logging.warning("Invalid ATR")
        return None

    entry = last1["close"]

    recent = b1[-8:]

    buffer = volatility * 0.3

    if direction == "BUY":

        swing = min(
            bar["low"] for bar in recent
        )

        sl = swing - buffer

        risk = entry - sl

        if risk <= 0:
            return None

        if risk > volatility * 3:
            logging.info("BUY rejected: stop loss too wide")
            return None

        tp1 = entry + risk
        tp2 = entry + risk * 2

    else:

        swing = max(
            bar["high"] for bar in recent
        )

        sl = swing + buffer

        risk = sl - entry

        if risk <= 0:
            return None

        if risk > volatility * 3:
            logging.info("SELL rejected: stop loss too wide")
            return None

        tp1 = entry - risk
        tp2 = entry - risk * 2

    zone = volatility * 0.10

    signal = {
        "direction": direction,
        "score": 100,
        "entry": entry,
        "zone_low": entry - zone,
        "zone_high": entry + zone,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "risk": risk,
        "atr": volatility,
        "b30": b30,
        "b15": b15,
        "b5": b5,
        "b1": b1
    }

    logging.info(
        "Valid setup found: %s",
        direction
    )

    return signal


# =========================================================
# CHART GENERATION
# =========================================================

def draw_chart(signal):

    fig, axes = plt.subplots(
        4,
        1,
        figsize=(14, 13),
        gridspec_kw={
            "height_ratios": [1, 1, 1, 1.2]
        }
    )

    datasets = [
        (signal["b30"], "30 MIN - EMA20 MAIN TREND"),
        (signal["b15"], "15 MIN - STRUCTURE"),
        (signal["b5"], "5 MIN - MOMENTUM"),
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
            f"XAUUSD | {signal['direction']} | "
            f"Score {signal['score']}",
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


# =========================================================
# TELEGRAM MESSAGE
# =========================================================

def telegram_send_message(message):

    url = (
        f"https://api.telegram.org/bot{TOKEN}/sendMessage"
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

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            "Telegram message was rejected"
        )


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
        f"ATR: {signal['atr']:.2f}\n"
        f"Risk: {signal['risk']:.2f}\n\n"
        "30m: Price position relative to EMA20 confirmed\n"
        "5m: 12-candle structure breakout confirmed\n"
        "5m: Momentum >= 3x previous 5 candles\n"
        "1m: Entry confirmation\n\n"
        "⚠️ Experimental market analysis. "
        "Not a guaranteed trading signal."
    )

    image = draw_chart(signal)

    url = (
        f"https://api.telegram.org/bot{TOKEN}/sendPhoto"
    )

    last_error = None

    try:

        for attempt in range(1, RETRY_ATTEMPTS + 1):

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

                result = response.json()

                if not result.get("ok"):
                    raise RuntimeError(
                        "Telegram rejected the chart"
                    )

                logging.info(
                    "Signal successfully sent to Telegram"
                )

                return

            except (
                requests.exceptions.RequestException,
                ValueError,
                RuntimeError
            ) as exc:

                last_error = exc

                logging.warning(
                    "Telegram photo attempt %s/%s failed: %s",
                    attempt,
                    RETRY_ATTEMPTS,
                    exc
                )

                if attempt < RETRY_ATTEMPTS:
                    time.sleep(attempt * 3)

        raise RuntimeError(
            f"Telegram photo delivery failed: {last_error}"
        )

    finally:
        image.close()


# =========================================================
# ERROR REPORTING
# =========================================================

def send_error_alert(error):

    if not TOKEN or not CHAT_ID:
        logging.error(
            "Cannot send error alert: Telegram secrets missing"
        )
        return

    message = (
        "⚠️ GOLD WATCH ERROR\n"
        "The analysis process failed.\n\n"
        f"Error: {str(error)[:700]}\n\n"
        "Check GitHub Actions logs."
    )

    try:

        telegram_send_message(message)

        logging.info("Error alert sent to Telegram")

    except Exception as exc:

        logging.error(
            "Could not send error alert: %s",
            exc
        )


# =========================================================
# MAIN
# =========================================================

def main():

    if not TOKEN or not CHAT_ID:

        raise RuntimeError(
            "TELEGRAM_TOKEN or TELEGRAM_CHAT_ID is missing"
        )

    logging.info("GOLD WATCH STARTED")

    signal = analyze()

    if signal is None:

        logging.info(
            "No valid setup. No Telegram signal sent."
        )

        return

    send_signal(signal)

    logging.info("GOLD WATCH FINISHED SUCCESSFULLY")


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
