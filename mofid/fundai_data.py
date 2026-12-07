"""Read-only Fundai API client for Tehran-market data.

Credentials are read only from FUNDAI_API_KEY (never from source or logs).
Paid endpoints are intentionally explicit: callers must choose symbols and
request limits; no full-market or streaming subscription is started implicitly.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo

from .observations import SampledBar
from .strategy import Candle

BASE_URL = "https://fundai.ir/api/data/v1"
TEHRAN = ZoneInfo("Asia/Tehran")
USER_AGENT = "mofid-ai-trader/1.0"


class FundaiError(RuntimeError):
    """Sanitized Fundai API error; never contains request headers or secrets."""


class FundaiStaleData(FundaiError):
    """Fundai returned a cached snapshot because its upstream source was stale."""


@dataclass(frozen=True)
class FundaiResponse:
    payload: dict
    status: int
    credits_charged: float | None
    credits_remaining: float | None
    request_id: str | None
    updated_at: str | None
    stale: str | None


def _api_key(api_key: str | None = None) -> str:
    value = (api_key or os.environ.get("FUNDAI_API_KEY") or "").strip()
    if not value:
        raise FundaiError("FUNDAI_API_KEY_MISSING")
    if len(value) > 512 or any(char.isspace() for char in value):
        raise FundaiError("FUNDAI_API_KEY_FORMAT_INVALID")
    return value


def _header_number(headers, name: str) -> float | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def request_json(
    path: str,
    *,
    params: Mapping[str, object] | None = None,
    api_key: str | None = None,
    timeout: float = 20.0,
    reject_stale: bool = True,
) -> FundaiResponse:
    """Make one authenticated JSON request and preserve source/credit metadata."""
    key = _api_key(api_key)
    clean_path = str(path or "").lstrip("/")
    if not clean_path or ".." in clean_path.split("/"):
        raise ValueError("invalid Fundai API path")
    query = {
        str(name): str(value)
        for name, value in (params or {}).items()
        if value is not None
    }
    url = BASE_URL + "/" + clean_path
    if query:
        url += "?" + urllib.parse.urlencode(query)

    request = urllib.request.Request(
        url,
        headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            body = response.read(12_000_000)
            headers = response.headers
    except urllib.error.HTTPError as exc:
        # Keep provider details that help diagnose setup, but never include URL
        # query values, request headers, or the API key.
        detail = "HTTP_" + str(int(exc.code))
        try:
            body = exc.read(16_384).decode("utf-8", errors="replace")
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                candidate = str(parsed.get("detail") or parsed.get("code") or "")
                if candidate and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", candidate):
                    detail += "_" + candidate
        except Exception:
            pass
        raise FundaiError("FUNDAI_" + detail) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise FundaiError("FUNDAI_NETWORK_UNAVAILABLE") from None

    if status != 200:
        raise FundaiError("FUNDAI_HTTP_" + str(status))
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FundaiError("FUNDAI_INVALID_JSON") from None
    if not isinstance(payload, dict):
        raise FundaiError("FUNDAI_RESPONSE_NOT_OBJECT")

    detail = payload.get("detail")
    if detail:
        safe_detail = str(detail)
        if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", safe_detail):
            raise FundaiError("FUNDAI_" + safe_detail)
        raise FundaiError("FUNDAI_API_ERROR")

    meta = payload.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    stale = meta.get("stale")
    if reject_stale and stale:
        raise FundaiStaleData("FUNDAI_SOURCE_STALE_" + str(stale)[:80])

    return FundaiResponse(
        payload=payload,
        status=status,
        credits_charged=_header_number(headers, "X-Credits-Charged"),
        credits_remaining=_header_number(headers, "X-Credits-Remaining"),
        request_id=str(headers.get("X-Request-Id") or "") or None,
        updated_at=str(meta.get("updated_at") or "") or None,
        stale=str(stale) if stale else None,
    )


def fetch_account(api_key: str | None = None) -> dict:
    """Free account check. Does not spend credits."""
    response = request_json("me/", api_key=api_key, reject_stale=False)
    data = response.payload.get("data")
    if not isinstance(data, dict):
        raise FundaiError("FUNDAI_ACCOUNT_SCHEMA_INVALID")
    key_info = data.get("key")
    key_info = key_info if isinstance(key_info, dict) else {}
    credits = data.get("credits")
    try:
        credits_number = int(credits)
    except (TypeError, ValueError, OverflowError):
        raise FundaiError("FUNDAI_ACCOUNT_CREDITS_INVALID") from None
    return {
        "client": str(data.get("client") or ""),
        "key_label": str(key_info.get("label") or ""),
        "key_masked": str(key_info.get("masked") or ""),
        "sandbox": bool(key_info.get("sandbox", False)),
        "credits_remaining": credits_number,
        "used_today": int(data.get("used_today") or 0),
        "limits": data.get("limits") if isinstance(data.get("limits"), dict) else {},
    }


def fetch_companies(
    *,
    symbols: Sequence[str] | None = None,
    limit: int = 1000,
    api_key: str | None = None,
) -> list[dict]:
    """Fetch the reference catalogue; normally a low-cost one-credit request."""
    if not 1 <= int(limit) <= 1000:
        raise ValueError("Fundai companies limit must be between 1 and 1000")
    params: dict[str, object] = {"limit": int(limit), "primary": "true"}
    if symbols:
        cleaned = [str(item).strip() for item in symbols if str(item).strip()]
        if cleaned:
            params["symbol"] = ",".join(cleaned)
    response = request_json("companies/", params=params, api_key=api_key)
    rows = response.payload.get("data")
    if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
        raise FundaiError("FUNDAI_COMPANIES_SCHEMA_INVALID")
    return rows


def fetch_market_watch(
    symbols: Sequence[str],
    *,
    api_key: str | None = None,
) -> FundaiResponse:
    """Fetch a bounded list only; a full-market request is never implicit."""
    cleaned = list(dict.fromkeys(str(item).strip() for item in symbols if str(item).strip()))
    if not 1 <= len(cleaned) <= 50:
        raise ValueError("Fundai market-watch requires 1 to 50 explicit symbols")
    return request_json(
        "market/watch/",
        params={"symbols": ",".join(cleaned)},
        api_key=api_key,
    )


def fetch_market_money_flow(
    *,
    limit: int = 30,
    from_date: str | None = None,
    api_key: str | None = None,
) -> list[dict]:
    """Fetch daily whole-market real-money flow history (roughly 1 credit / 2 days)."""
    if not 1 <= int(limit) <= 1000:
        raise ValueError("Fundai money-flow limit must be between 1 and 1000")
    response = request_json(
        "market/money-flow/",
        params={"limit": int(limit), "from": from_date},
        api_key=api_key,
    )
    rows = response.payload.get("data")
    if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
        raise FundaiError("FUNDAI_MONEY_FLOW_SCHEMA_INVALID")
    return rows


def fetch_company_prices(
    company_slug: str,
    *,
    limit: int = 120,
    from_date: str | None = None,
    api_key: str | None = None,
) -> list[dict]:
    """Fetch daily prices and real/legal traded values for one symbol."""
    slug = str(company_slug or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", slug):
        raise ValueError("invalid Fundai company slug")
    if not 1 <= int(limit) <= 1000:
        raise ValueError("Fundai prices limit must be between 1 and 1000")
    response = request_json(
        f"companies/{slug}/prices/",
        params={"limit": int(limit), "from": from_date},
        api_key=api_key,
    )
    rows = response.payload.get("data")
    if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
        raise FundaiError("FUNDAI_PRICES_SCHEMA_INVALID")
    return rows


def _date_int(value: object) -> int:
    text = str(value or "").strip().replace("-", "").replace("/", "")
    if not re.fullmatch(r"\d{8}", text):
        return 0
    try:
        date = datetime.strptime(text, "%Y%m%d")
    except ValueError:
        return 0
    return int(date.strftime("%Y%m%d"))


def to_historical_flow_rows(
    rows: Sequence[Mapping[str, object]],
    *,
    ins_code: str,
) -> list[dict]:
    """Convert Fundai's actual traded-value fields into the shared flow schema."""
    result = []
    code = str(ins_code or "").strip()
    if not code:
        raise ValueError("ins_code is required for flow history")
    for row in rows:
        day = _date_int(row.get("date"))
        keys = (
            "individual_buy_traded_value_rial",
            "individual_sell_traded_value_rial",
            "institutional_buy_traded_value_rial",
            "institutional_sell_traded_value_rial",
        )
        values = [row.get(key) for key in keys]
        if not day or any(value is None for value in values):
            continue
        result.append({
            "insCode": code,
            "recDate": day,
            "buy_I_Value": values[0],
            "sell_I_Value": values[1],
            "buy_N_Value": values[2],
            "sell_N_Value": values[3],
        })
    return result


def build_daily_bars(
    rows: Sequence[Mapping[str, object]],
    *,
    symbol: str,
) -> list[SampledBar]:
    """Build ascending daily bars and adjust prior prices across reference changes."""
    if not str(symbol or "").strip():
        raise ValueError("symbol cannot be empty")

    raw: list[dict[str, float | int]] = []
    for row in rows:
        day = _date_int(row.get("date"))
        if not day:
            continue
        close = _positive_number(row.get("close_rial"))
        opening = _positive_number(row.get("open_rial"))
        high = _positive_number(row.get("high_rial"))
        low = _positive_number(row.get("low_rial"))
        volume = _positive_number(row.get("volume"))
        previous_close = _positive_number(row.get("previous_close_rial"))
        value = _positive_number(row.get("value_rial"))
        if close is None or volume is None:
            continue
        opening = opening or close
        high = high or max(opening, close)
        low = low or min(opening, close)
        if low > min(opening, close) or high < max(opening, close) or high < low:
            continue
        raw.append({
            "trade_date": day,
            "open": opening,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "value": value or close * volume,
            "previous_close": previous_close or 0.0,
        })

    by_date = {int(item["trade_date"]): item for item in raw}
    raw = [by_date[key] for key in sorted(by_date)]
    if not raw:
        return []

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
        day = int(item["trade_date"])
        text = str(day)
        timestamp = datetime(
            int(text[:4]), int(text[4:6]), int(text[6:8]),
            12, 30, tzinfo=TEHRAN,
        )
        adjusted_volume = float(item["volume"]) / scale
        bars.append(SampledBar(
            symbol=str(symbol),
            timestamp_ms=int(timestamp.timestamp() * 1000),
            trade_date=day,
            candle=Candle(
                open=float(item["open"]) * scale,
                high=float(item["high"]) * scale,
                low=float(item["low"]) * scale,
                close=float(item["close"]) * scale,
                volume=adjusted_volume,
            ),
            volume_delta=adjusted_volume,
            value_delta=float(item["value"]),
            freshness_seconds=0.0,
            quality="FUNDAI_DAILY_OHLC_WITH_REFERENCE_ADJUSTMENT",
        ))
    return bars


def _positive_number(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) and parsed > 0 else None


def market_context_from_money_flow(rows: Sequence[Mapping[str, object]]) -> dict | None:
    """Normalize the latest whole-market money-flow row into the regime schema."""
    valid = [item for item in rows if isinstance(item, Mapping) and _date_int(item.get("date"))]
    if not valid:
        return None
    latest = max(valid, key=lambda item: _date_int(item.get("date")))
    advancers = latest.get("advancers")
    decliners = latest.get("decliners")
    try:
        adv = int(advancers)
        dec = int(decliners)
    except (TypeError, ValueError, OverflowError):
        return None
    total = adv + dec
    if total < 25:
        return None
    return {
        "trade_date": _date_int(latest.get("date")),
        "advancers": adv,
        "decliners": dec,
        "unchanged": 0,
        "valid_rows": total,
        "advance_ratio": adv / total,
        "index_change": None,
        "equal_weighted_index_change": None,
        "market_overview_fresh": "0",
        "individual_net_flow_rial": latest.get("individual_net_flow_rial"),
        "fixed_income_individual_net_flow_rial": latest.get("fixed_income_individual_net_flow_rial"),
        "source": "FUNDAI_MARKET_MONEY_FLOW",
    }


def configured_symbols(value: str | None = None) -> list[str]:
    """Read an explicit, bounded symbol watchlist from env/configuration."""
    raw = value if value is not None else os.environ.get("FUNDAI_SYMBOLS", "")
    values = list(dict.fromkeys(
        token.strip() for token in str(raw).split(",") if token.strip()
    ))
    if len(values) > 50:
        raise ValueError("FUNDAI_SYMBOLS is capped at 50 symbols")
    if any(len(item) > 60 for item in values):
        raise ValueError("FUNDAI_SYMBOLS contains an invalid symbol")
    return values
