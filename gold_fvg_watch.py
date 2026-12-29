
import os
import time
import math
import json
import base64
import logging
import requests

from datetime import datetime, timezone, timedelta


# =====================================================
# GOLD FVG SCALPING WATCH
# Independent XAUUSD strategy
# =====================================================

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY")
GITHUB_REF_NAME = os.getenv("GITHUB_REF_NAME", "main")

BASE = "https://biquote.io/api"
SYMBOL = "XAUUSD"

STATE_PATH = ".github/gold_fvg_state.json"
STATE_LIMIT = 100

TIMEOUT = (10, 30)
RETRIES = 3

PIVOT_LEFT = 2
PIVOT_RIGHT = 2

BODY_LOOKBACK = 10
DISPLACEMENT_MULTIPLIER = 1.2

ATR_PERIOD = 14
MIN_FVG_ATR = 0.10
SL_BUFFER_ATR = 0.15
MAX_STOP_ATR = 1.5

MAX_SETUP_AGE = 12
MAX_ENTRY_FVG_AGE = 5
ORDER_EXPIRY = 5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

session = requests.Session()
session.headers.update({
    "User-Agent": "Gold-FVG-Watch/2.0"
})


# =====================================================
# NETWORK
# =====================================================

def request_retry(method, url, **kwargs):

    error = None

    for attempt in range(1, RETRIES + 1):
        try:
            response = session.request(
                method,
                url,
                **kwargs
            )

            response.raise_for_status()
            return response

        except requests.RequestException as exc:
            error = exc

            logging.warning(
                "Request attempt %s failed: %s",
                attempt,
                exc
            )

            if attempt < RETRIES:
                time.sleep(attempt * 3)

    raise RuntimeError(str(error))


# =====================================================
# MARKET DATA
# =====================================================

def get_bars(interval):

    url = f"{BASE}/{SYMBOL}/ohlc"

    response = request_retry(
        "GET",
        url,
        params={
            "interval": interval,
            "limit": 200
        },
        timeout=TIMEOUT
    )

    data = response.json()

    if not isinstance(data, dict):
        raise RuntimeError("Invalid market data")

    raw = data.get("bars")

    if not isinstance(raw, list):
        raise RuntimeError("Missing candles")

    bars = []

    for item in raw:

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

            if not all(math.isfinite(x) for x in values):
                continue

            if candle["high"] < max(values):
                continue

            if candle["low"] > min(values):
                continue

            bars.append(candle)

        except (KeyError, ValueError, TypeError):
            continue

    bars.sort(key=lambda x: x["time"])

    unique = {}

    for candle in bars:
        unique[candle["time"]] = candle

    bars = list(unique.values())

    if len(bars) < 60:
        raise RuntimeError(
            f"Not enough candles: {interval}"
        )

    return bars


# =====================================================
# DATA FRESHNESS
# =====================================================

def fresh(bars, minutes):

    if not bars:
        return False

    close_time = (
        bars[-1]["time"]
        + timedelta(minutes=minutes)
    )

    age = datetime.now(timezone.utc) - close_time

    return (
        timedelta(seconds=0)
        <= age
        <= timedelta(minutes=minutes * 4)
    )


# =====================================================
# ATR
# =====================================================

def calculate_atr(bars, period=14):

    if len(bars) < period + 1:
        return 0

    ranges = []

    for i in range(1, len(bars)):

        current = bars[i]
        previous = bars[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        )

        ranges.append(tr)

    return sum(ranges[-period:]) / period


# =====================================================
# PIVOTS
# =====================================================

def pivot_low(bars, index):

    if index < PIVOT_LEFT:
        return False

    if index + PIVOT_RIGHT >= len(bars):
        return False

    value = bars[index]["low"]

    left = bars[index-PIVOT_LEFT:index]
    right = bars[index+1:index+PIVOT_RIGHT+1]

    return (
        all(value < x["low"] for x in left)
        and all(value < x["low"] for x in right)
    )


def pivot_high(bars, index):

    if index < PIVOT_LEFT:
        return False

    if index + PIVOT_RIGHT >= len(bars):
        return False

    value = bars[index]["high"]

    left = bars[index-PIVOT_LEFT:index]
    right = bars[index+1:index+PIVOT_RIGHT+1]

    return (
        all(value > x["high"] for x in left)
        and all(value > x["high"] for x in right)
    )


# =====================================================
# FVG
# =====================================================

def detect_fvg(bars, index, direction):

    if index < 2:
        return None

    first = bars[index - 2]
    third = bars[index]

    if direction == "BUY":

        low = first["high"]
        high = third["low"]

        if high <= low:
            return None

    else:

        low = third["high"]
        high = first["low"]

        if high <= low:
            return None

    return {
        "low": low,
        "high": high,
        "mid": (low + high) / 2,
        "time": third["time"],
        "index": index
    }


# =====================================================
# DISPLACEMENT
# =====================================================

def displacement(bars, index, direction):

    if index < BODY_LOOKBACK + 1:
        return False

    candle = bars[index]

    bodies = [
        abs(x["close"] - x["open"])
        for x in bars[index-BODY_LOOKBACK:index]
    ]

    average = sum(bodies) / len(bodies)

    body = abs(candle["close"] - candle["open"])

    if average <= 0:
        return False

    if body < average * DISPLACEMENT_MULTIPLIER:
        return False

    if direction == "BUY":
        return candle["close"] > candle["open"]

    return candle["close"] < candle["open"]


# =====================================================
# 5M LIQUIDITY SWEEP + MSS + FVG
# =====================================================

def find_setup(bars):

    setups = []
    last_index = len(bars) - 1

    for i in range(20, last_index + 1):

        # BUY: sweep below a confirmed swing low
        for p in range(
            max(PIVOT_LEFT, i - 15),
            i - PIVOT_RIGHT
        ):

            if not pivot_low(bars, p):
                continue

            swing = bars[p]["low"]
            sweep = bars[i]

            if not (
                sweep["low"] < swing
                and sweep["close"] > swing
            ):
                continue

            highs = [
                bars[j]["high"]
                for j in range(
                    max(PIVOT_LEFT, p + 1),
                    i - PIVOT_RIGHT
                )
                if pivot_high(bars, j)
            ]

            if not highs:
                continue

            resistance = max(highs)

            for k in range(
                i + 1,
                min(i + 7, last_index + 1)
            ):

                if bars[k]["close"] <= resistance:
                    continue

                for f in range(
                    k,
                    min(k + 4, last_index + 1)
                ):

                    if not displacement(bars, f, "BUY"):
                        continue

                    gap = detect_fvg(bars, f, "BUY")

                    if not gap:
                        continue

                    atr = calculate_atr(
                        bars[:f + 1],
                        ATR_PERIOD
                    )

                    if atr <= 0:
                        continue

                    if gap["high"] - gap["low"] < atr * MIN_FVG_ATR:
                        continue

                    setups.append({
                        "direction": "BUY",
                        "gap": gap,
                        "sweep_index": i,
                        "mss_index": k,
                        "index": f
                    })

                    break

                break

        # SELL: sweep above a confirmed swing high
        for p in range(
            max(PIVOT_LEFT, i - 15),
            i - PIVOT_RIGHT
        ):

            if not pivot_high(bars, p):
                continue

            swing = bars[p]["high"]
            sweep = bars[i]

            if not (
                sweep["high"] > swing
                and sweep["close"] < swing
            ):
                continue

            lows = [
                bars[j]["low"]
                for j in range(
                    max(PIVOT_LEFT, p + 1),
                    i - PIVOT_RIGHT
                )
                if pivot_low(bars, j)
            ]

            if not lows:
                continue

            support = min(lows)

            for k in range(
                i + 1,
                min(i + 7, last_index + 1)
            ):

                if bars[k]["close"] >= support:
                    continue

                for f in range(
                    k,
                    min(k + 4, last_index + 1)
                ):

                    if not displacement(bars, f, "SELL"):
                        continue

                    gap = detect_fvg(bars, f, "SELL")

                    if not gap:
                        continue

                    atr = calculate_atr(
                        bars[:f + 1],
                        ATR_PERIOD
                    )

                    if atr <= 0:
                        continue

                    if gap["high"] - gap["low"] < atr * MIN_FVG_ATR:
                        continue

                    setups.append({
                        "direction": "SELL",
                        "gap": gap,
                        "sweep_index": i,
                        "mss_index": k,
                        "index": f
                    })

                    break

                break

    if not setups:
        return None

    setups.sort(
        key=lambda x: x["index"],
        reverse=True
    )

    for setup in setups:

        age = last_index - setup["index"]

        if age > MAX_SETUP_AGE:
            continue

        gap = setup["gap"]
        later = bars[setup["index"] + 1:]

        if setup["direction"] == "BUY":

            if any(x["low"] <= gap["low"] for x in later):
                continue

        else:

            if any(x["high"] >= gap["high"] for x in later):
                continue

        return setup

    return None


# =====================================================
# 1M RETRACEMENT + FVG
# =====================================================

def find_entry_fvg(bars, setup):

    gap5 = setup["gap"]
    direction = setup["direction"]

    start = next(
        (
            i for i, bar in enumerate(bars)
            if bar["time"] >= gap5["time"]
        ),
        None
    )

    if start is None:
        return None

    retrace_index = None
    latest = len(bars) - 1

    for i in range(start, latest + 1):

        candle = bars[i]

        # First wait for price to enter the 5m FVG.
        if retrace_index is None:

            if (
                candle["low"] <= gap5["high"]
                and candle["high"] >= gap5["low"]
            ):
                retrace_index = i

            continue

        # The 1m FVG must form after the retracement candle.
        if i <= retrace_index:
            continue

        gap1 = detect_fvg(bars, i, direction)

        if not gap1:
            continue

        atr = calculate_atr(
            bars[:i + 1],
            ATR_PERIOD
        )

        if atr <= 0:
            continue

        if gap1["high"] - gap1["low"] < atr * MIN_FVG_ATR:
            continue

        age = latest - i

        if age > MAX_ENTRY_FVG_AGE:
            continue

        later = bars[i + 1:]

        if direction == "BUY":

            if any(x["low"] <= gap1["low"] for x in later):
                continue

        else:

            if any(x["high"] >= gap1["high"] for x in later):
                continue

        return gap1

    return None


# =====================================================
# STOP LOSS AND TARGETS
# =====================================================

def calculate_levels(bars, direction, entry):

    atr = calculate_atr(bars, ATR_PERIOD)

    if atr <= 0:
        return None

    recent = bars[-8:]
    buffer = atr * SL_BUFFER_ATR

    if direction == "BUY":

        swing = min(x["low"] for x in recent)
        sl = swing - buffer
        risk = entry - sl

        if risk <= 0 or risk > atr * MAX_STOP_ATR:
            return None

        tp1 = entry + risk
        tp2 = entry + risk * 2

    else:

        swing = max(x["high"] for x in recent)
        sl = swing + buffer
        risk = sl - entry

        if risk <= 0 or risk > atr * MAX_STOP_ATR:
            return None

        tp1 = entry - risk
        tp2 = entry - risk * 2

    return {
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "risk": risk,
        "atr": atr
    }


# =====================================================
# ANALYSIS
# =====================================================

def analyze():

    logging.info("GOLD FVG ANALYSIS STARTED")

    b5 = get_bars("5m")
    b1 = get_bars("1m")

    if not fresh(b5, 5):
        logging.warning("5m data stale")
        return None

    if not fresh(b1, 1):
        logging.warning("1m data stale")
        return None

    setup = find_setup(b5)

    if not setup:
        logging.info("No valid 5m liquidity setup")
        return None

    gap1 = find_entry_fvg(b1, setup)

    if not gap1:
        logging.info("No valid 1m FVG after retracement")
        return None

    direction = setup["direction"]
    entry = gap1["mid"]
    current = b1[-1]["close"]

    # Do not alert if the proposed midpoint has already passed.
    if direction == "BUY" and current <= entry:
        return None

    if direction == "SELL" and current >= entry:
        return None

    levels = calculate_levels(
        b1,
        direction,
        entry
    )

    if not levels:
        logging.info("Invalid or oversized stop loss")
        return None

    if direction == "BUY":

        if current < setup["gap"]["low"]:
            return None

    else:

        if current > setup["gap"]["high"]:
            return None

    return {
        "direction": direction,
        "entry": entry,
        "fvg_low": gap1["low"],
        "fvg_high": gap1["high"],
        "fvg_time": gap1["time"],
        "setup_low": setup["gap"]["low"],
        "setup_high": setup["gap"]["high"],
        "current": current,
        "sl": levels["sl"],
        "tp1": levels["tp1"],
        "tp2": levels["tp2"],
        "risk": levels["risk"],
        "atr": levels["atr"]
    }


# =====================================================
# PERSISTENT DUPLICATE PROTECTION
# =====================================================

def signal_fingerprint(signal):

    return "|".join([
        signal["direction"],
        signal["fvg_time"].isoformat(),
        f'{signal["setup_low"]:.2f}',
        f'{signal["setup_high"]:.2f}',
        f'{signal["fvg_low"]:.2f}',
        f'{signal["fvg_high"]:.2f}'
    ])


def github_headers():

    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        raise RuntimeError("GitHub state configuration missing")

    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }


def load_signal_state():

    url = (
        f"https://api.github.com/repos/"
        f"{GITHUB_REPOSITORY}/contents/{STATE_PATH}"
    )

    response = session.get(
        url,
        headers=github_headers(),
        params={"ref": GITHUB_REF_NAME},
        timeout=TIMEOUT
    )

    if response.status_code == 404:
        return [], None

    response.raise_for_status()

    payload = response.json()

    decoded = base64.b64decode(
        payload.get("content", "")
    ).decode("utf-8")

    state = json.loads(decoded) if decoded.strip() else {}

    keys = state.get("sent_signals", [])

    if not isinstance(keys, list):
        keys = []

    return keys, payload.get("sha")


def save_signal_state(keys, sha):

    url = (
        f"https://api.github.com/repos/"
        f"{GITHUB_REPOSITORY}/contents/{STATE_PATH}"
    )

    content = json.dumps(
        {"sent_signals": keys[-STATE_LIMIT:]},
        ensure_ascii=False,
        indent=2
    )

    encoded = base64.b64encode(
        content.encode("utf-8")
    ).decode("ascii")

    payload = {
        "message": "Update Gold FVG alert state",
        "content": encoded,
        "branch": GITHUB_REF_NAME
    }

    if sha:
        payload["sha"] = sha

    response = session.put(
        url,
        headers=github_headers(),
        json=payload,
        timeout=TIMEOUT
    )

    response.raise_for_status()


# =====================================================
# TELEGRAM
# =====================================================

def send_telegram(message):

    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram secrets missing")

    url = (
        f"https://api.telegram.org/"
        f"bot{TOKEN}/sendMessage"
    )

    response = request_retry(
        "POST",
        url,
        data={
            "chat_id": CHAT_ID,
            "text": message
        },
        timeout=TIMEOUT
    )

    if not response.json().get("ok"):
        raise RuntimeError("Telegram delivery failed")


def send_signal(signal):

    direction = signal["direction"]

    emoji = "🟢" if direction == "BUY" else "🔴"

    message = (
        f"🟡 GOLD FVG SCALPING {emoji}\n"
        f"Symbol: XAUUSD\n"
        f"Direction: {direction}\n\n"

        f"Liquidity Sweep: CONFIRMED\n"
        f"5m MSS: CONFIRMED\n"
        f"5m FVG: "
        f"{signal['setup_low']:.2f} - "
        f"{signal['setup_high']:.2f}\n\n"

        f"1m FVG: "
        f"{signal['fvg_low']:.2f} - "
        f"{signal['fvg_high']:.2f}\n"

        f"Entry 50%: {signal['entry']:.2f}\n"
        f"Entry type: LIMIT\n\n"

        f"Stop Loss: {signal['sl']:.2f}\n"
        f"TP1: {signal['tp1']:.2f}\n"
        f"TP2: {signal['tp2']:.2f}\n\n"

        f"Risk: {signal['risk']:.2f}\n"
        f"ATR: {signal['atr']:.2f}\n"
        f"Order expiry suggestion: {ORDER_EXPIRY} candles\n\n"

        "⚠️ Experimental analysis only.\n"
        "No automatic trade execution."
    )

    send_telegram(message)

    logging.info("Telegram signal sent")


# =====================================================
# MAIN
# =====================================================

def main():

    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram configuration missing")

    signal = analyze()

    if signal is None:
        logging.info("No valid FVG signal")
        return

    key = signal_fingerprint(signal)

    sent_keys, state_sha = load_signal_state()

    if key in sent_keys:
        logging.info("Duplicate setup already alerted; skipping")
        return

    # Send alert first; save state only after successful delivery.
    send_signal(signal)

    sent_keys.append(key)

    save_signal_state(
        sent_keys,
        state_sha
    )

    logging.info("FVG state saved successfully")


if __name__ == "__main__":

    try:
        main()

    except Exception as exc:

        logging.exception("GOLD FVG FAILED")

        try:
            send_telegram(
                "⚠️ GOLD FVG ERROR\n"
                f"{type(exc).__name__}: {str(exc)[:500]}"
            )
        except Exception:
            logging.exception("Error alert failed")

        raise

    finally:
        session.close()
