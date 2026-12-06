"""Convert official TSETMC trade-history ticks into native one-minute bars."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from math import isfinite
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from .observations import SampledBar
from .strategy import Candle

TEHRAN = ZoneInfo("Asia/Tehran")
QUALITY = "NATIVE_TSETMC_TICK_AGGREGATED_1M"


def _number(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def _h_even_seconds(value: object) -> int | None:
    number = _number(value)
    if number is None or number < 0:
        return None
    raw = int(number)
    hour = raw // 10000
    minute = (raw % 10000) // 100
    second = raw % 100
    if hour > 23 or minute > 59 or second > 59:
        return None
    return hour * 3600 + minute * 60 + second


def _date_parts(trade_date: int) -> tuple[int, int, int]:
    text = str(int(trade_date))
    if len(text) != 8:
        raise ValueError("trade_date must be YYYYMMDD")
    return int(text[:4]), int(text[4:6]), int(text[6:8])


def build_tick_minute_bars(
    rows: Iterable[Mapping[str, object]],
    *,
    symbol: str,
    trade_date: int,
    session_start: str = "09:00",
    session_end: str = "12:30",
) -> list[SampledBar]:
    """Aggregate non-cancelled TSETMC transactions into 1-minute OHLCV bars.

    Ticks are sorted by (hEven, nTran) because source order is not guaranteed.
    Empty minutes between the first and last valid tick are forward-filled with
    zero volume/value; there is no extrapolation after the last trade.
    """
    if not symbol.strip():
        raise ValueError("symbol cannot be empty")
    year, month, day = _date_parts(trade_date)

    try:
        start_hour, start_minute = (int(part) for part in session_start.split(":"))
        end_hour, end_minute = (int(part) for part in session_end.split(":"))
    except (AttributeError, ValueError):
        raise ValueError("session times must be HH:MM") from None
    start_seconds = start_hour * 3600 + start_minute * 60
    end_seconds = end_hour * 3600 + end_minute * 60
    if not 0 <= start_seconds < end_seconds <= 86400:
        raise ValueError("invalid session window")

    valid: list[tuple[int, int, float, float]] = []
    seen_trade_ids: set[int] = set()
    for row in rows:
        try:
            cancelled = row.get("canceled", 0)
            if str(cancelled).strip().lower() in {"1", "true", "yes"}:
                continue
            seconds = _h_even_seconds(row.get("hEven"))
            price = _number(row.get("pTran"))
            quantity = _number(row.get("qTitTran"))
            sequence = _number(row.get("nTran")) or 0
            if seconds is None or price is None or quantity is None:
                continue
            if price <= 0 or quantity <= 0 or not start_seconds <= seconds <= end_seconds:
                continue
            trade_id = int(sequence)
            if trade_id > 0:
                if trade_id in seen_trade_ids:
                    continue
                seen_trade_ids.add(trade_id)
            valid.append((seconds, trade_id, price, quantity))
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue

    if not valid:
        return []

    valid.sort(key=lambda tick: (tick[0], tick[1]))
    grouped: dict[int, list[tuple[int, int, float, float]]] = defaultdict(list)
    for seconds, sequence, price, quantity in valid:
        minute_of_day = seconds // 60
        grouped[minute_of_day].append((seconds, sequence, price, quantity))

    first_minute = min(grouped)
    last_minute = max(grouped)
    bars: list[SampledBar] = []
    last_close: float | None = None

    for minute_of_day in range(first_minute, last_minute + 1):
        minute_ticks = grouped.get(minute_of_day, [])
        if minute_ticks:
            minute_ticks.sort(key=lambda tick: (tick[0], tick[1]))
            prices = [tick[2] for tick in minute_ticks]
            quantities = [tick[3] for tick in minute_ticks]
            high = max(prices)
            low = min(prices)
            close = prices[-1]
            volume = sum(quantities)
            value = sum(price * quantity for price, quantity in zip(prices, quantities))
            last_close = close
            trade_count = len(minute_ticks)
        else:
            if last_close is None:
                continue
            high = low = close = last_close
            volume = 0.0
            value = 0.0
            trade_count = 0

        hour = minute_of_day // 60
        minute = minute_of_day % 60
        timestamp = datetime(
            year, month, day, hour, minute, tzinfo=TEHRAN
        )
        timestamp_ms = int(timestamp.timestamp() * 1000)
        bars.append(SampledBar(
            symbol=symbol,
            timestamp_ms=timestamp_ms,
            trade_date=int(trade_date),
            candle=Candle(open=minute_ticks[0][2] if minute_ticks else last_close, high=high, low=low, close=close, volume=volume),
            volume_delta=volume,
            value_delta=value,
            freshness_seconds=0.0,
            quality=QUALITY,
        ))

    return bars
