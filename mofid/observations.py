"""Convert read-only TSETMC snapshots into clearly-labelled sampled bars.

Market-watch snapshots are point observations, not exchange-native OHLC bars.
The high/low fields on a market-watch row are session extremes, so this module
does not misuse them as one-minute candle extrema. It builds sampled ranges
between consecutive observations and derives per-interval volume/value deltas
from cumulative session counters.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from .strategy import Candle

TEHRAN = ZoneInfo("Asia/Tehran")


@dataclass(frozen=True)
class MarketObservation:
    symbol: str
    snapshot_ms: int
    trade_date: int
    event_time: int
    last_price: float
    cumulative_volume: float
    cumulative_value: float
    trade_count: float


@dataclass(frozen=True)
class SampledBar:
    symbol: str
    timestamp_ms: int
    trade_date: int
    candle: Candle
    volume_delta: float
    value_delta: float
    freshness_seconds: float
    quality: str = "SAMPLED_POINT_TO_POINT_NOT_NATIVE_OHLC"


def _event_datetime(date_number: int, time_number: int) -> datetime | None:
    try:
        date_text = str(int(date_number))
        time_value = int(time_number)
        if len(date_text) != 8:
            return None
        hour = time_value // 10000
        minute = (time_value % 10000) // 100
        second = time_value % 100
        if hour > 23 or minute > 59 or second > 59 or min(hour, minute, second) < 0:
            return None
        return datetime(
            int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]),
            hour, minute, second, tzinfo=TEHRAN
        )
    except (TypeError, ValueError, OverflowError):
        return None


def _finite_positive(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def build_sampled_bars(
    rows: Sequence[Mapping[str, object]] | Iterable[Mapping[str, object]],
    *,
    max_event_age_seconds: float = 300.0,
    max_snapshot_gap_seconds: float = 90.0,
) -> list[SampledBar]:
    """Build ordered point-to-point bars from a single symbol's stored history.

    Expects rows returned by the Cloudflare monitor history route. No future
    event times, stale snapshots, duplicate timestamps, negative counter
    deltas, or cross-session joins are accepted.
    """
    if max_event_age_seconds <= 0 or max_snapshot_gap_seconds <= 0:
        raise ValueError("age and gap limits must be positive")

    parsed: list[MarketObservation] = []
    for row in rows:
        try:
            symbol = str(row.get("symbol") or "").strip()
            snapshot_ms = int(row.get("snapshot_slot_ms"))
            trade_date = int(row.get("trade_date"))
            event_time = int(row.get("event_time"))
            last_price = _finite_positive(row.get("last_price"))
            cumulative_volume = float(row.get("traded_volume") or 0)
            cumulative_value = float(row.get("traded_value") or 0)
            trade_count = float(row.get("trade_count") or 0)
            captured_ms = int(row.get("captured_at_ms") or snapshot_ms)
        except (TypeError, ValueError, OverflowError):
            continue

        if (
            not symbol
            or last_price is None
            or not isfinite(cumulative_volume)
            or not isfinite(cumulative_value)
            or not isfinite(trade_count)
            or min(cumulative_volume, cumulative_value, trade_count) < 0
        ):
            continue

        event_dt = _event_datetime(trade_date, event_time)
        if event_dt is None:
            continue
        captured_dt = datetime.fromtimestamp(captured_ms / 1000.0, TEHRAN)
        age = (captured_dt - event_dt).total_seconds()
        if age < -30 or age > max_event_age_seconds:
            continue

        parsed.append(MarketObservation(
            symbol=symbol,
            snapshot_ms=snapshot_ms,
            trade_date=trade_date,
            event_time=event_time,
            last_price=last_price,
            cumulative_volume=cumulative_volume,
            cumulative_value=cumulative_value,
            trade_count=trade_count,
        ))

    parsed.sort(key=lambda item: item.snapshot_ms)
    unique: dict[int, MarketObservation] = {}
    for item in parsed:
        unique[item.snapshot_ms] = item

    observations = list(unique.values())
    bars: list[SampledBar] = []
    previous: MarketObservation | None = None

    for item in observations:
        if previous is not None and item.trade_date != previous.trade_date:
            previous = None

        volume_delta = item.cumulative_volume
        value_delta = item.cumulative_value
        if previous is not None:
            gap = (item.snapshot_ms - previous.snapshot_ms) / 1000.0
            if gap <= 0 or gap > max_snapshot_gap_seconds:
                previous = item
                continue
            volume_delta = max(0.0, item.cumulative_volume - previous.cumulative_volume)
            value_delta = max(0.0, item.cumulative_value - previous.cumulative_value)
            high = max(previous.last_price, item.last_price)
            low = min(previous.last_price, item.last_price)
        else:
            high = low = item.last_price

        event_dt = _event_datetime(item.trade_date, item.event_time)
        captured_ms = item.snapshot_ms
        age = 0.0
        if event_dt is not None:
            captured_dt = datetime.fromtimestamp(captured_ms / 1000.0, TEHRAN)
            age = max(0.0, (captured_dt - event_dt).total_seconds())

        bars.append(SampledBar(
            symbol=item.symbol,
            timestamp_ms=item.snapshot_ms,
            trade_date=item.trade_date,
            candle=Candle(
                high=high,
                low=low,
                close=item.last_price,
                volume=volume_delta,
            ),
            volume_delta=volume_delta,
            value_delta=value_delta,
            freshness_seconds=age,
        ))
        previous = item

    return bars
