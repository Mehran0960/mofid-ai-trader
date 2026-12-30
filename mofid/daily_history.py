"""Read and adjust TSETMC daily OHLCV history for swing-horizon research.

The source is a public, community-documented TSETMC endpoint rather than a
broker execution API. Corporate-action discontinuities are adjusted backward
using the next session's reported previous-close reference where available.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import urllib.parse
import os
from datetime import datetime
from math import isfinite
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from .observations import SampledBar
from .strategy import Candle

TEHRAN = ZoneInfo("Asia/Tehran")
TSETMC_API = "https://cdn.tsetmc.com/api"
QUALITY = "NATIVE_TSETMC_ADJUSTED_DAILY_OHLC"
BOURSE_VIEW_QUALITY = "MOFID_BOURSEVIEW_ADJUSTED_DAILY_OHLC"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _number(value: object) -> float | None:
    try:
        if value is None:
            return None
        result = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def build_adjusted_daily_bars(
    rows: Iterable[Mapping[str, object]],
    *,
    symbol: str,
    quality: str = QUALITY,
) -> list[SampledBar]:
    """Build ascending daily bars and adjust earlier prices for corporate actions.

    For each session, TSETMC's priceYesterday is compared with the prior row's
    pClosing. A material ratio is applied to all earlier prices and inversely to
    earlier share volume. This keeps the technical series continuous across
    reported reference-price adjustments; it does not replace issuer-level
    corporate-action validation.
    """
    if not symbol.strip():
        raise ValueError("symbol cannot be empty")

    raw: list[dict[str, float | int]] = []
    for row in rows:
        try:
            trade_date = int(row.get("dEven"))
            date_text = str(trade_date)
            if len(date_text) != 8:
                continue
            # Validate the calendar date before accepting the record.
            datetime(
                int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]),
                tzinfo=TEHRAN,
            )
        except (TypeError, ValueError, OverflowError):
            continue

        close = _number(row.get("pClosing"))
        if close is None or close <= 0:
            continue
        opening = _number(row.get("priceFirst"))
        high = _number(row.get("priceMax"))
        low = _number(row.get("priceMin"))
        volume = _number(row.get("qTotTran5J"))
        value = _number(row.get("qTotCap"))
        previous_close = _number(row.get("priceYesterday"))

        opening = opening if opening is not None and opening > 0 else close
        high = high if high is not None and high > 0 else max(opening, close)
        low = low if low is not None and low > 0 else min(opening, close)
        volume = volume if volume is not None and volume > 0 else 0.0
        value = value if value is not None and value > 0 else close * volume

        if low > min(opening, close) or high < max(opening, close) or high < low:
            continue
        if volume <= 0:
            continue

        raw.append({
            "trade_date": trade_date,
            "open": opening,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "value": value,
            "previous_close": previous_close or 0.0,
        })

    # Deduplicate multiple records for a date, retaining the final source row.
    by_date: dict[int, dict[str, float | int]] = {}
    for item in raw:
        by_date[int(item["trade_date"])] = item
    raw = [by_date[key] for key in sorted(by_date)]
    if not raw:
        return []

    # When a later reference price differs from the previous raw close, the
    # adjustment factor rescales all earlier observations onto the later basis.
    scales = [1.0] * len(raw)
    for index in range(1, len(raw)):
        prior_close = float(raw[index - 1]["close"])
        reference = float(raw[index]["previous_close"])
        if prior_close <= 0 or reference <= 0:
            continue
        factor = reference / prior_close
        if not isfinite(factor) or not 0.05 <= factor <= 20.0:
            continue
        if abs(factor - 1.0) <= 0.001:
            continue
        for earlier in range(index):
            scales[earlier] *= factor

    bars: list[SampledBar] = []
    for item, scale in zip(raw, scales):
        trade_date = int(item["trade_date"])
        date_text = str(trade_date)
        timestamp = datetime(
            int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]),
            12, 30, tzinfo=TEHRAN,
        )
        volume = float(item["volume"]) / scale
        bars.append(SampledBar(
            symbol=symbol,
            timestamp_ms=int(timestamp.timestamp() * 1000),
            trade_date=trade_date,
            candle=Candle(
                open=float(item["open"]) * scale,
                high=float(item["high"]) * scale,
                low=float(item["low"]) * scale,
                close=float(item["close"]) * scale,
                volume=volume,
            ),
            volume_delta=volume,
            value_delta=float(item["value"]),
            freshness_seconds=0.0,
            quality=quality,
        ))
    return bars


def fetch_daily_history(item: Mapping[str, object]) -> tuple[str, list[SampledBar], bool]:
    """Fetch one public daily history via the allowlisted Cloudflare cache Worker.

    GitHub-hosted runners cannot reliably reach TSETMC's public gateways
    directly. The Cloudflare Worker accepts only instruments observed in the
    latest market-session universe and caches normalised OHLCV rows in D1.
    Returns (symbol key, bars, failed).
    """
    code = str(item.get("ins_code") or item.get("isin") or "").strip().upper()
    symbol = str(item.get("symbol") or "").strip()
    is_valid_identifier = code.isdigit() or (
        len(code) == 12 and code[:2].isalpha() and code.isalnum()
    )
    if not is_valid_identifier or not symbol:
        return "", [], True

    base_url = os.environ.get(
        "MOFID_MARKET_MONITOR_BASE_URL",
        "https://mofid-market-monitor.m-hoseyni-6966.workers.dev",
    ).rstrip("/")
    query = urllib.parse.urlencode({"ins_code": code})
    request = urllib.request.Request(
        base_url + "/daily-history?" + query,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )
    key = f"{symbol}|{code}"
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if int(response.status) != 200:
                return key, [], True
            payload = json.loads(response.read(5_000_000).decode("utf-8-sig"))
    except urllib.error.HTTPError as exc:
        # A code not present in the latest observed market universe is a
        # normal no-history result, not a network failure.
        if exc.code == 404:
            return key, [], False
        return key, [], True
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return key, [], True

    if not isinstance(payload, dict) or payload.get("status") != "DAILY_HISTORY_READY":
        return key, [], True
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        return key, [], False

    source = str(payload.get("source") or "")
    quality = QUALITY
    if source == "mofid-bourseview-adjusted-history":
        if payload.get("quality") != BOURSE_VIEW_QUALITY:
            return key, [], True
        quality = BOURSE_VIEW_QUALITY
    bars = build_adjusted_daily_bars(rows, symbol=key, quality=quality)
    return key, bars, False
