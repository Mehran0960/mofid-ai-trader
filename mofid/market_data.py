"""Small, read-only client for the public TSETMC market-watch snapshot.

The endpoint is community-documented rather than an official broker trading API.
It is used for discovery/monitoring only and is never used to place orders.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


MARKET_WATCH_URL = "https://cdn.tsetmc.com/api/ClosingPrice/GetMarketWatch"
MARKET_WATCH_URLS = (
    MARKET_WATCH_URL,
    "https://cdn10.tsetmc.com/api/ClosingPrice/GetMarketWatch",
)
CLIENT_TYPE_ALL_URL = "https://cdn.tsetmc.com/api/ClientType/GetClientTypeAll"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TEHRAN = ZoneInfo("Asia/Tehran")
MAX_SOURCE_HTTP_DATE_AGE_SECONDS = 180


class MarketDataUnavailable(RuntimeError):
    """Raised when the public market-data source is unavailable or malformed."""


def fetch_market_watch(
    timeout: float = 20.0,
    *,
    with_best_limits: bool = False,
    retries: int = 2,
    retry_delay_seconds: float = 1.5,
) -> dict:
    """Fetch one market-wide snapshot; never logs or persists raw rows.

    When true, also requests the five-level public order book, needed for
    demand/supply pressure analysis. The default stays lightweight.
    """
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")
    if not isinstance(retries, int) or isinstance(retries, bool) or not 0 <= retries <= 3:
        raise ValueError("retries must be an integer between 0 and 3")
    if not 0 <= retry_delay_seconds <= 5:
        raise ValueError("retry_delay_seconds must be between 0 and 5 seconds")

    params: list[tuple[str, str]] = [
        ("market", "0"),
        ("industrialGroup", ""),
        *[(f"paperTypes[{i}]", str(i + 1)) for i in range(9)],
        ("showTraded", "false"),
        ("withBestLimits", "true" if with_best_limits else "false"),
        ("hEven", "0"),
        ("RefID", "0"),
    ]
    body_rows = None
    source_host = None
    source_date_header = None
    source_response_tehran_date = None
    source_date_age_seconds = None
    last_error: MarketDataUnavailable | None = None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json,text/plain,*/*",
        "Referer": "https://www.tsetmc.com/",
        "Origin": "https://www.tsetmc.com",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    # The secondary TSETMC CDN is an established mirror also used by the
    # deployed read-only Cloudflare monitor. Retry transient failures on the
    # primary first, then fail over without relaxing any quote-quality checks.
    for source_url in MARKET_WATCH_URLS:
        url = f"{source_url}?{urlencode(params)}"
        request = Request(url, headers=headers, method="GET")
        for attempt in range(retries + 1):
            try:
                with urlopen(request, timeout=timeout) as response:
                    status = getattr(response, "status", 200)
                    if status != 200:
                        last_error = MarketDataUnavailable(
                            f"market-data HTTP status {status}"
                        )
                        break
                    response_headers = getattr(response, "headers", None)
                    response_date = (
                        response_headers.get("Date")
                        if hasattr(response_headers, "get") else None
                    )
                    body = response.read(12_000_000)
                try:
                    payload = json.loads(body.decode("utf-8-sig"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    last_error = MarketDataUnavailable(
                        "market-data source returned non-JSON content"
                    )
                    break

                candidate_rows = (
                    payload.get("marketwatch")
                    if isinstance(payload, dict)
                    else payload
                )
                if not isinstance(candidate_rows, list) or not candidate_rows:
                    last_error = MarketDataUnavailable(
                        "market-watch response contained no rows"
                    )
                    break
                if not all(isinstance(row, dict) for row in candidate_rows):
                    last_error = MarketDataUnavailable(
                        "market-watch response had an unexpected row format"
                    )
                    break

                body_rows = candidate_rows
                source_host = source_url.split("/", 3)[2]
                source_date_header = response_date
                if isinstance(response_date, str) and response_date.strip():
                    try:
                        parsed_source_date = parsedate_to_datetime(response_date)
                        if parsed_source_date.tzinfo is None:
                            parsed_source_date = parsed_source_date.replace(tzinfo=timezone.utc)
                        parsed_source_date = parsed_source_date.astimezone(timezone.utc)
                        source_response_tehran_date = int(
                            parsed_source_date.astimezone(TEHRAN).strftime("%Y%m%d")
                        )
                        source_date_age_seconds = abs(
                            (datetime.now(timezone.utc) - parsed_source_date).total_seconds()
                        )
                    except (TypeError, ValueError, OverflowError):
                        source_response_tehran_date = None
                        source_date_age_seconds = None
                break
            except HTTPError as exc:
                # Retry only temporary upstream throttling/server errors.
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                    retry_after = None
                    try:
                        retry_after = float(exc.headers.get("Retry-After"))
                    except (TypeError, ValueError, AttributeError):
                        pass
                    delay = (
                        min(5.0, max(0.0, retry_after))
                        if retry_after is not None
                        else retry_delay_seconds * (attempt + 1)
                    )
                    if delay:
                        time.sleep(min(5.0, delay))
                    continue
                last_error = MarketDataUnavailable(
                    f"market-data HTTP status {exc.code}"
                )
                break
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < retries:
                    delay = min(5.0, retry_delay_seconds * (attempt + 1))
                    if delay:
                        time.sleep(delay)
                    continue
                last_error = MarketDataUnavailable(
                    f"market-data request failed ({type(exc).__name__})"
                )
                break

        if body_rows is not None:
            break

    if body_rows is None:
        raise last_error or MarketDataUnavailable(
            "all TSETMC market-watch sources were unavailable"
        )

    # Return metadata only. The caller must explicitly decide whether to retain
    # selected, non-sensitive quote fields in memory for analysis.
    return {
        "source": "TSETMC public market-watch endpoint",
        "source_host": source_host,
        "source_date_header": source_date_header,
        "source_response_tehran_date": source_response_tehran_date,
        "source_date_age_seconds": source_date_age_seconds,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "row_count": len(body_rows),
        "rows": body_rows,
    }


def fetch_client_type_all(timeout: float = 20.0) -> dict:
    """Fetch TSETMC's bulk real/legal buyer-seller table (read-only).

    This experimental bulk endpoint may reflect the last trading day rather
    than a verified current intraday snapshot. It is retained for research and
    must not be used by the live capital-flow engine. Live monitoring uses
    GetClientType/{insCode}/1/0 for sampled instruments.
    """
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")

    request = Request(
        CLIENT_TYPE_ALL_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.tsetmc.com/",
            "Origin": "https://www.tsetmc.com",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(8_000_000)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise MarketDataUnavailable(
            f"client-type request failed ({type(exc).__name__})"
        ) from None

    if status != 200:
        raise MarketDataUnavailable(f"client-type HTTP status {status}")
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MarketDataUnavailable("client-type source returned non-JSON content") from None

    rows = payload.get("clientTypeAllDto") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise MarketDataUnavailable("client-type response contained no rows")
    if not all(isinstance(row, dict) for row in rows):
        raise MarketDataUnavailable("client-type response had an unexpected row format")

    return {
        "source": "TSETMC ClientType/GetClientTypeAll",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "row_count": len(rows),
        "rows": rows,
    }


def fetch_client_type_snapshot(ins_code: str, timeout: float = 8.0) -> dict:
    """Fetch the current-day real/legal buyer-seller snapshot for one instrument."""
    code = str(ins_code or "").strip()
    if not re.fullmatch(r"\d{5,24}", code):
        raise ValueError("ins_code must be a 5-24 digit TSETMC instrument code")
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")

    request = Request(
        f"https://cdn.tsetmc.com/api/ClientType/GetClientType/{code}/1/0",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.tsetmc.com/",
            "Origin": "https://www.tsetmc.com",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(256_000)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise MarketDataUnavailable("current client-type request failed") from None

    if status != 200:
        raise MarketDataUnavailable(f"current client-type HTTP status {status}")
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MarketDataUnavailable("current client-type source returned non-JSON content") from None

    row = payload.get("clientType") if isinstance(payload, dict) else None
    if isinstance(row, list) and len(row) == 1:
        row = row[0]
    if not isinstance(row, dict):
        raise MarketDataUnavailable("current client-type response had an unexpected schema")

    required = ("buy_I_Volume", "sell_I_Volume", "buy_N_Volume", "sell_N_Volume")
    if not any(key in row for key in required):
        raise MarketDataUnavailable("current client-type response omitted flow fields")

    result = dict(row)
    result["insCode"] = code
    return result


def fetch_client_type_snapshots(
    ins_codes: list[str] | tuple[str, ...],
    *,
    timeout: float = 8.0,
    max_workers: int = 8,
) -> dict:
    """Fetch current-day client-type snapshots for a bounded symbol sample.

    Requests are concurrent but deliberately capped to avoid hammering TSETMC.
    Partial failures are returned as diagnostics; callers must enforce a
    minimum join-coverage threshold before trusting the resulting flow report.
    """
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")
    if not 1 <= max_workers <= 16:
        raise ValueError("max_workers must be between 1 and 16")

    codes = list(dict.fromkeys(str(code or "").strip() for code in ins_codes))
    codes = [code for code in codes if re.fullmatch(r"\d{5,24}", code)]
    if len(codes) > 200:
        raise ValueError("current client-type sample is capped at 200 instruments")

    rows: list[dict] = []
    failed: list[str] = []
    if codes:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(codes))) as executor:
            futures = {
                executor.submit(fetch_client_type_snapshot, code, timeout): code
                for code in codes
            }
            for future in as_completed(futures):
                code = futures[future]
                try:
                    rows.append(future.result())
                except (MarketDataUnavailable, TimeoutError, OSError, ValueError):
                    failed.append(code)

    rows.sort(key=lambda row: str(row.get("insCode") or ""))
    return {
        "source": "TSETMC ClientType/GetClientType/{insCode}/1/0",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_count": len(codes),
        "row_count": len(rows),
        "failed_count": len(failed),
        "failed_codes": failed,
        "rows": rows,
    }



def fetch_client_type_history_day(
    ins_code: str,
    trade_date: int | str,
    timeout: float = 10.0,
) -> dict:
    """Fetch one completed session's real/legal flow, usable after market close."""
    code = str(ins_code or "").strip()
    if not re.fullmatch(r"\d{5,24}", code):
        raise ValueError("ins_code must be a 5-24 digit TSETMC instrument code")
    raw_date = str(trade_date).strip().replace("-", "").replace("/", "")
    if not re.fullmatch(r"\d{8}", raw_date):
        raise ValueError("trade_date must be Gregorian YYYYMMDD")
    try:
        parsed_date = datetime.strptime(raw_date, "%Y%m%d")
    except ValueError:
        raise ValueError("trade_date must be a valid Gregorian date") from None
    if parsed_date.strftime("%Y%m%d") != raw_date:
        raise ValueError("trade_date must be a valid Gregorian date")
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")

    request = Request(
        f"https://cdn.tsetmc.com/api/ClientType/GetClientTypeHistory/{code}/{raw_date}",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.tsetmc.com/",
            "Origin": "https://www.tsetmc.com",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(256_000)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise MarketDataUnavailable("historical client-type request failed") from None

    if status != 200:
        raise MarketDataUnavailable(f"historical client-type HTTP status {status}")
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MarketDataUnavailable("historical client-type source returned non-JSON content") from None

    row = payload.get("clientType") if isinstance(payload, dict) else None
    if isinstance(row, list) and len(row) == 1:
        row = row[0]
    if not isinstance(row, dict):
        raise MarketDataUnavailable("historical client-type response had an unexpected schema")
    row_code = str(row.get("insCode") or row.get("ins_code") or code).strip()
    if row_code != code:
        raise MarketDataUnavailable("historical client-type instrument identity mismatch")
    row_date = str(row.get("recDate") or row.get("dEven") or raw_date).replace("-", "").replace("/", "")
    if row_date != raw_date:
        raise MarketDataUnavailable("historical client-type trade-date mismatch")

    required = ("buy_I_Value", "sell_I_Value", "buy_N_Value", "sell_N_Value")
    if not all(key in row for key in required):
        raise MarketDataUnavailable("historical client-type response omitted reported value fields")
    result = dict(row)
    result["insCode"] = code
    result["recDate"] = int(raw_date)
    return result


def fetch_client_type_history_days(
    ins_codes: list[str] | tuple[str, ...],
    trade_date: int | str,
    *,
    timeout: float = 10.0,
    max_workers: int = 4,
) -> dict:
    """Fetch a bounded set of historical ClientType rows for one completed day."""
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")
    if not 1 <= max_workers <= 8:
        raise ValueError("max_workers must be between 1 and 8")
    raw_date = str(trade_date).strip().replace("-", "").replace("/", "")
    if not re.fullmatch(r"\d{8}", raw_date):
        raise ValueError("trade_date must be Gregorian YYYYMMDD")
    try:
        datetime.strptime(raw_date, "%Y%m%d")
    except ValueError:
        raise ValueError("trade_date must be a valid Gregorian date") from None

    codes = list(dict.fromkeys(str(code or "").strip() for code in ins_codes))
    codes = [code for code in codes if re.fullmatch(r"\d{5,24}", code)]
    if len(codes) > 200:
        raise ValueError("historical client-type sample is capped at 200 instruments")

    rows: list[dict] = []
    failed: list[str] = []
    if codes:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(codes))) as executor:
            futures = {
                executor.submit(fetch_client_type_history_day, code, raw_date, timeout): code
                for code in codes
            }
            for future in as_completed(futures):
                code = futures[future]
                try:
                    rows.append(future.result())
                except (MarketDataUnavailable, TimeoutError, OSError, ValueError):
                    failed.append(code)

    rows.sort(key=lambda row: str(row.get("insCode") or ""))
    return {
        "source": "TSETMC ClientType/GetClientTypeHistory/{insCode}/{DEven}",
        "trade_date": int(raw_date),
        "requested_count": len(codes),
        "row_count": len(rows),
        "failed_count": len(failed),
        "failed_codes": failed,
        "rows": rows,
    }


def fetch_client_type_history(
    ins_code: str,
    timeout: float = 8.0,
    *,
    max_rows: int = 10000,
) -> dict:
    """Fetch the instrument's complete daily real/legal-flow history.

    This is the preferred source for after-hours 3/5/20-session analysis:
    one request returns all daily observations. Callers must retain only
    completed dates and must never treat the latest partial row as final.
    """
    code = str(ins_code or "").strip()
    if not re.fullmatch(r"\d{5,24}", code):
        raise ValueError("ins_code must be a 5-24 digit TSETMC instrument code")
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")
    if not 1 <= max_rows <= 10000:
        raise ValueError("max_rows must be between 1 and 10000")

    request = Request(
        f"https://cdn.tsetmc.com/api/ClientType/GetClientTypeHistory/{code}",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.tsetmc.com/",
            "Origin": "https://www.tsetmc.com",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(5_000_000)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise MarketDataUnavailable("historical client-type series request failed") from None

    if status != 200:
        raise MarketDataUnavailable(f"historical client-type series HTTP status {status}")
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MarketDataUnavailable("historical client-type series returned non-JSON content") from None

    rows = payload.get("clientType") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise MarketDataUnavailable("historical client-type series had an unexpected schema")
    if len(rows) > max_rows:
        raise MarketDataUnavailable("historical client-type series exceeded the configured row limit")

    normalized = []
    seen_dates = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_code = str(row.get("insCode") or row.get("ins_code") or code).strip()
        if row_code != code:
            raise MarketDataUnavailable("historical client-type series instrument identity mismatch")
        raw_date = str(row.get("recDate") or row.get("dEven") or "").replace("-", "").replace("/", "")
        if not re.fullmatch(r"\d{8}", raw_date):
            continue
        try:
            datetime.strptime(raw_date, "%Y%m%d")
        except ValueError:
            continue
        if raw_date in seen_dates:
            continue
        seen_dates.add(raw_date)
        item = dict(row)
        item["insCode"] = code
        item["recDate"] = int(raw_date)
        normalized.append(item)

    normalized.sort(key=lambda item: int(item["recDate"]))
    return {
        "source": "TSETMC ClientType/GetClientTypeHistory/{insCode}",
        "ins_code": code,
        "row_count": len(normalized),
        "rows": normalized,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
