"""Authenticated, public-market-only ingestion for Mofid quote batches.

GitHub Actions exchanges a short-lived OIDC token for permission to append
sanitized exchange quotes to a Cloudflare D1 feed. No credentials, balances,
holdings, orders or browser tokens are sent to this service.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Callable, Mapping, Sequence

INGEST_URL = "https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev/ingest"
BROKER_FEED_BASE_URL = "https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev"
OIDC_AUDIENCE = "mofid-broker-market-feed"
MAX_QUOTES_PER_BATCH = 500
NO_WRITE_SCHEMA_PROBE_ROWS = 31


class BrokerMarketFeedError(RuntimeError):
    """The quote batch could not be uploaded with certainty."""


def _safe_server_code(value: object) -> str:
    """Extract only a short machine code from a broker-feed response."""
    if not isinstance(value, str):
        return ""
    code = re.sub(r"[^A-Za-z0-9_]+", "_", value.strip().upper()).strip("_")
    return code[:64]


def build_quote_payload(
    quotes: Sequence[Mapping[str, object]],
    *,
    captured_at_ms: int,
    trade_date: int,
) -> dict:
    """Return a strictly allowlisted, validated public market-data payload."""
    if not isinstance(quotes, Sequence) or isinstance(quotes, (str, bytes)):
        raise ValueError("quotes must be a sequence")
    if not 1 <= len(quotes) <= MAX_QUOTES_PER_BATCH:
        raise ValueError("quote batch size outside allowed bounds")
    if isinstance(captured_at_ms, bool) or int(captured_at_ms) <= 0:
        raise ValueError("captured_at_ms must be positive")
    if isinstance(trade_date, bool) or not re.fullmatch(r"[0-9]{8}", str(trade_date)):
        raise ValueError("trade_date must be YYYYMMDD")

    cleaned: list[dict] = []
    seen: set[str] = set()
    for source in quotes:
        if not isinstance(source, Mapping):
            raise ValueError("quote row must be a mapping")
        isin = str(source.get("isin") or "").strip()[:40]
        symbol = str(source.get("symbol") or "").strip()[:80]
        market_class = str(source.get("market_class") or "instrument_specific").strip()[:40]
        code = str(source.get("tsetmc_ins_code") or "").strip()
        if not isin or not symbol or isin in seen:
            raise ValueError("missing or duplicate quote identity")
        if code and not re.fullmatch(r"[0-9]{5,24}", code):
            raise ValueError("invalid TSETMC code")
        def number(name: str, *, optional: bool = False) -> float | None:
            value = source.get(name)
            if value is None and optional:
                return None
            try:
                result = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("invalid numeric field") from None
            if result < 0:
                raise ValueError("negative numeric field")
            return result
        last = number("last_price")
        close = number("close_price")
        traded_value = number("traded_value_rial")
        traded_shares = number("traded_shares")
        if not last or not close:
            raise ValueError("last and close prices must be positive")
        if traded_value is None or traded_shares is None:
            raise ValueError("quote row is missing current-session turnover or volume fields")
        bid = number("best_buy_price", optional=True)
        ask = number("best_sell_price", optional=True)
        event_date = source.get("tsetmc_event_date")
        event_time = source.get("tsetmc_event_time")
        event_age = source.get("market_watch_age_seconds")
        if code and event_age is None:
            raise ValueError("mapped broker quote is missing TSETMC freshness metadata")
        if event_age is not None:
            try:
                event_date = int(event_date)
                event_time = int(event_time)
                event_age = float(event_age)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("invalid TSETMC event metadata") from None
            if event_date != int(trade_date) or not 1 <= event_time <= 235959:
                raise ValueError("TSETMC event metadata does not match trade session")
            if not -60 <= event_age <= 240:
                raise ValueError("TSETMC market-watch row is stale")
        else:
            event_date = None
            event_time = None
        cleaned.append({
            "isin": isin,
            "symbol": symbol,
            "market_class": market_class,
            "tsetmc_ins_code": code or None,
            "tsetmc_event_date": event_date,
            "tsetmc_event_time": event_time,
            "market_watch_age_seconds": round(event_age) if event_age is not None else None,
            "last_price": last,
            "close_price": close,
            "traded_value_rial": traded_value,
            "traded_shares": traded_shares,
            "best_buy_price": bid,
            "best_sell_price": ask,
        })
        seen.add(isin)

    return {
        "schema_version": 1,
        "captured_at_ms": int(captured_at_ms),
        "trade_date": int(trade_date),
        "quotes": cleaned,
    }


def request_github_oidc_token(
    audience: str = OIDC_AUDIENCE,
    *,
    environ: Mapping[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
) -> str:
    """Obtain a fresh one-use GitHub Actions OIDC token for the ingest audience."""
    env = os.environ if environ is None else environ
    base_url = str(env.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "").strip()
    request_token = str(env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or "").strip()
    if not base_url or not request_token:
        raise BrokerMarketFeedError("GITHUB_OIDC_ENVIRONMENT_UNAVAILABLE")
    parts = urllib.parse.urlsplit(base_url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key != "audience"]
    query.append(("audience", audience))
    url = urllib.parse.urlunsplit((
        parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment
    ))
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": "Bearer " + request_token,
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with opener(request, timeout=10) as response:
            payload = json.loads(response.read(32_000).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise BrokerMarketFeedError("GITHUB_OIDC_TOKEN_REQUEST_FAILED") from None
    token = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(token, str) or len(token) < 100:
        raise BrokerMarketFeedError("GITHUB_OIDC_TOKEN_RESPONSE_INVALID")
    return token


def verify_ingest_oidc_without_write(
    *,
    ingest_url: str = INGEST_URL,
    environ: Mapping[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
    captured_at_ms: int | None = None,
    trade_date: int | None = None,
) -> dict:
    """Verify GitHub OIDC authorization without writing any quote or audit row.

    The Worker validates the OIDC token first, then rejects the deliberately
    empty quote list with QUOTE_BATCH_SIZE_INVALID before its D1 write section.
    This distinguishes an authenticated workflow from an edge-level 403 or
    an OIDC policy rejection without mutating the market database.
    """
    from zoneinfo import ZoneInfo
    import time

    token = request_github_oidc_token(environ=environ, opener=opener)
    now_ms = int(time.time() * 1000) if captured_at_ms is None else int(captured_at_ms)
    session_date = (
        int(datetime.now(ZoneInfo("Asia/Tehran")).strftime("%Y%m%d"))
        if trade_date is None else int(trade_date)
    )
    if now_ms <= 0 or not re.fullmatch(r"[0-9]{8}", str(session_date)):
        raise ValueError("invalid no-write OIDC probe timestamp")

    # Empty quotes are intentionally invalid; Worker returns before inserting
    # the one-time jti or writing broker_market_snapshots.
    payload = {
        "schema_version": 1,
        "captured_at_ms": now_ms,
        "trade_date": session_date,
        "quotes": [],
    }
    request = urllib.request.Request(
        ingest_url,
        data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-market-feed-ingest/1.0",
        },
        method="POST",
    )
    try:
        with opener(request, timeout=15) as response:
            status = int(getattr(response, "status", 200))
            body = response.read(4096)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            body = exc.read(4096)
        except OSError:
            body = b""
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrokerMarketFeedError("BROKER_FEED_OIDC_PROBE_RESPONSE_UNCERTAIN") from None

    try:
        response_data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        response_data = {}

    if status == 400 and isinstance(response_data, dict) and response_data.get("error") == "QUOTE_BATCH_SIZE_INVALID":
        return {"status": "AUTHORIZED_NO_WRITE", "database_write": False}
    if status == 401:
        code = _safe_server_code(
            response_data.get("code") or response_data.get("error")
        ) if isinstance(response_data, dict) else ""
        raise BrokerMarketFeedError(
            "BROKER_FEED_OIDC_REJECTED" + ("_" + code if code else "")
        )
    if status == 403:
        raise BrokerMarketFeedError("BROKER_FEED_EDGE_BLOCKED_403")
    raise BrokerMarketFeedError("BROKER_FEED_OIDC_PROBE_UNEXPECTED_STATUS_" + str(status))



def _safe_response_metadata(headers: object) -> str:
    """Return only bounded, non-secret edge response metadata."""
    if not hasattr(headers, "get"):
        return ""
    items = []
    for header, label in (
        ("CF-Ray", "CF_RAY"),
        ("Server", "SERVER"),
        ("Content-Type", "CONTENT_TYPE"),
    ):
        try:
            raw = headers.get(header, "")
        except Exception:
            raw = ""
        if not isinstance(raw, str):
            continue
        value = raw.split(";", 1)[0].strip()
        value = re.sub(r"[^A-Za-z0-9]+", "_", value.upper()).strip("_")[:64]
        if value:
            items.append(label + "_" + value)
    return "_".join(items)[:180]


def verify_ingest_schema_without_write(
    *,
    ingest_url: str = INGEST_URL,
    environ: Mapping[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
    captured_at_ms: int | None = None,
    trade_date: int | None = None,
) -> dict:
    """Probe a realistic quote batch while guaranteeing rejection before any D1 write.

    Thirty rows have a complete, valid synthetic public-market schema and one
    sentinel row has last_price=0. The Worker must reject the entire batch with
    QUOTE_SCHEMA_INVALID before consuming the OIDC replay JTI or writing quotes.
    This exercises the same payload shape and approximate row count as a live
    Mofid batch without sending real quotes or changing the database.
    """
    from zoneinfo import ZoneInfo
    import time

    token = request_github_oidc_token(environ=environ, opener=opener)
    now_ms = int(time.time() * 1000) if captured_at_ms is None else int(captured_at_ms)
    session_date = (
        int(datetime.now(ZoneInfo("Asia/Tehran")).strftime("%Y%m%d"))
        if trade_date is None else int(trade_date)
    )
    if now_ms <= 0 or not re.fullmatch(r"[0-9]{8}", str(session_date)):
        raise ValueError("invalid no-write schema probe timestamp")

    quotes = []
    for index in range(NO_WRITE_SCHEMA_PROBE_ROWS):
        price = 10_000 + index * 10
        quotes.append({
            "isin": f"IRO1DIAGNOSTIC{index:04d}",
            "symbol": f"نمونه آزمایشی {index:03d}",
            "market_class": "equity",
            "tsetmc_ins_code": str(123450000 + index),
            "tsetmc_event_date": session_date,
            "tsetmc_event_time": 90000 + index,
            "market_watch_age_seconds": 30,
            # Exactly one invalid sentinel makes the Worker reject the whole
            # batch before the replay-JTI insert and before any quote write.
            "last_price": 0 if index == 0 else price,
            "close_price": price,
            "traded_value_rial": 100_000_000 + index,
            "traded_shares": 10_000 + index,
            "best_buy_price": price - 10,
            "best_sell_price": price + 10,
        })
    payload = {
        "schema_version": 1,
        "captured_at_ms": now_ms,
        "trade_date": session_date,
        "quotes": quotes,
    }
    request = urllib.request.Request(
        ingest_url,
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-market-feed-ingest/1.0",
        },
        method="POST",
    )
    response_headers = None
    try:
        with opener(request, timeout=15) as response:
            status = int(getattr(response, "status", 200))
            response_headers = getattr(response, "headers", None)
            body = response.read(4096)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        response_headers = getattr(exc, "headers", None)
        try:
            body = exc.read(4096)
        except OSError:
            body = b""
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrokerMarketFeedError("BROKER_FEED_SCHEMA_PROBE_RESPONSE_UNCERTAIN") from None

    try:
        response_data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        response_data = {}

    if status == 400 and isinstance(response_data, dict) and response_data.get("error") == "QUOTE_SCHEMA_INVALID":
        return {
            "status": "SCHEMA_REJECTED_NO_WRITE",
            "database_write": False,
            "synthetic_rows": NO_WRITE_SCHEMA_PROBE_ROWS,
        }
    if status == 401:
        code = _safe_server_code(
            response_data.get("code") or response_data.get("error")
        ) if isinstance(response_data, dict) else ""
        raise BrokerMarketFeedError(
            "BROKER_FEED_SCHEMA_PROBE_OIDC_REJECTED" + ("_" + code if code else "")
        )
    if status == 403:
        raise BrokerMarketFeedError(
            "BROKER_FEED_SCHEMA_PROBE_EDGE_BLOCKED_403_"
            + _safe_response_metadata(response_headers)
        )
    raise BrokerMarketFeedError("BROKER_FEED_SCHEMA_PROBE_UNEXPECTED_STATUS_" + str(status))




def verify_quote_batch_without_write(
    quotes: Sequence[Mapping[str, object]],
    *,
    captured_at_ms: int,
    trade_date: int,
    ingest_url: str = INGEST_URL,
    environ: Mapping[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
) -> dict:
    """Validate a real, sanitized Mofid quote batch without writing any row.

    The same public quote identities and values are sent, but the first row's
    last_price is deliberately set to zero. The Worker must reject the entire
    batch with QUOTE_SCHEMA_INVALID before its replay-JTI insert and before
    writing broker_market_snapshots. This isolates payload/edge acceptance from
    the later D1 write path without logging or persisting any quote values.
    """
    payload = build_quote_payload(
        quotes,
        captured_at_ms=captured_at_ms,
        trade_date=trade_date,
    )
    if not payload["quotes"]:
        raise ValueError("quote batch is empty")
    payload["quotes"][0]["last_price"] = 0

    token = request_github_oidc_token(environ=environ, opener=opener)
    request = urllib.request.Request(
        ingest_url,
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-market-feed-ingest/1.0",
        },
        method="POST",
    )
    response_headers = None
    try:
        with opener(request, timeout=15) as response:
            status = int(getattr(response, "status", 200))
            response_headers = getattr(response, "headers", None)
            body = response.read(4096)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        response_headers = getattr(exc, "headers", None)
        try:
            body = exc.read(4096)
        except OSError:
            body = b""
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrokerMarketFeedError("BROKER_FEED_REAL_QUOTE_PROBE_RESPONSE_UNCERTAIN") from None

    try:
        response_data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        response_data = {}

    if status == 400 and isinstance(response_data, dict) and response_data.get("error") == "QUOTE_SCHEMA_INVALID":
        valid_quotes = response_data.get("valid_quotes")
        try:
            valid_quotes = int(valid_quotes)
        except (TypeError, ValueError):
            valid_quotes = -1
        if valid_quotes == len(payload["quotes"]) - 1:
            return {
                "status": "REAL_QUOTE_SCHEMA_REJECTED_NO_WRITE",
                "database_write": False,
                "quote_rows": len(payload["quotes"]),
                "schema_valid_quotes": valid_quotes,
            }
        raise BrokerMarketFeedError("BROKER_FEED_REAL_QUOTE_PROBE_SCHEMA_COUNT_MISMATCH")
    if status == 401:
        code = _safe_server_code(
            response_data.get("code") or response_data.get("error")
        ) if isinstance(response_data, dict) else ""
        raise BrokerMarketFeedError(
            "BROKER_FEED_REAL_QUOTE_PROBE_OIDC_REJECTED" + ("_" + code if code else "")
        )
    if status == 403:
        raise BrokerMarketFeedError(
            "BROKER_FEED_REAL_QUOTE_PROBE_EDGE_BLOCKED_403_"
            + _safe_response_metadata(response_headers)
        )
    raise BrokerMarketFeedError("BROKER_FEED_REAL_QUOTE_PROBE_UNEXPECTED_STATUS_" + str(status))

def ingest_quote_batch(
    quotes: Sequence[Mapping[str, object]],
    *,
    captured_at_ms: int,
    trade_date: int,
    ingest_url: str = INGEST_URL,
    environ: Mapping[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
) -> dict:
    """Upload one quote batch using a fresh, one-time OIDC token."""
    payload = build_quote_payload(
        quotes, captured_at_ms=captured_at_ms, trade_date=trade_date
    )
    token = request_github_oidc_token(environ=environ, opener=opener)
    request = urllib.request.Request(
        ingest_url,
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-market-feed-ingest/1.0",
        },
        method="POST",
    )
    try:
        with opener(request, timeout=15) as response:
            result = json.loads(response.read(32_000).decode("utf-8"))
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        # Never retry automatically: an ambiguous ingest may already have stored
        # the batch. Extract only a machine code; never log or return the raw body.
        server_code = ""
        try:
            error_payload = json.loads(exc.read(4096).decode("utf-8"))
            if isinstance(error_payload, dict):
                server_code = _safe_server_code(
                    error_payload.get("code") or error_payload.get("error")
                )
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            pass
        suffix = "_" + server_code if server_code else ""
        edge_metadata = _safe_response_metadata(getattr(exc, "headers", None))
        if edge_metadata:
            suffix += "_" + edge_metadata
        raise BrokerMarketFeedError("BROKER_FEED_HTTP_" + str(exc.code) + suffix) from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise BrokerMarketFeedError("BROKER_FEED_RESPONSE_UNCERTAIN") from None
    if not 200 <= int(status) < 300 or not isinstance(result, dict) or result.get("accepted") is not True:
        server_code = _safe_server_code(
            result.get("code") or result.get("error")
        ) if isinstance(result, dict) else ""
        suffix = "_" + server_code if server_code else ""
        raise BrokerMarketFeedError("BROKER_FEED_REJECTED" + suffix)
    stored = int(result.get("stored_quotes") or 0)
    if stored != len(payload["quotes"]):
        raise BrokerMarketFeedError("BROKER_FEED_COUNT_MISMATCH")
    return {"status": "STORED", "stored_quotes": stored}


def fetch_broker_universe(
    trade_date: int,
    *,
    base_url: str = BROKER_FEED_BASE_URL,
    opener: Callable = urllib.request.urlopen,
) -> dict:
    """Fetch the latest persisted broker session for daily-history discovery only.

    TSETMC identifiers are preferred when present; valid broker ISINs are the
    explicit fallback. The prices returned here are never treated as live
    quotes, signal inputs or execution evidence.
    """
    if isinstance(trade_date, bool) or not re.fullmatch(r"[0-9]{8}", str(trade_date)):
        raise ValueError("trade_date must be YYYYMMDD")
    url = base_url.rstrip("/") + "/session-universe?" + urllib.parse.urlencode({
        "limit": 1000,
    })
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-broker-universe-discovery/1.0",
        },
        method="GET",
    )
    try:
        with opener(request, timeout=15) as response:
            payload = json.loads(response.read(2_000_000).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise BrokerMarketFeedError("BROKER_UNIVERSE_UNAVAILABLE") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise BrokerMarketFeedError("BROKER_UNIVERSE_SCHEMA_INVALID")

    try:
        session_date = int(payload.get("trade_date") or 0)
    except (TypeError, ValueError, OverflowError):
        session_date = 0
    if session_date < 20100101 or session_date > int(trade_date):
        raise BrokerMarketFeedError("BROKER_UNIVERSE_TRADE_DATE_INVALID")

    rows = []
    seen = set()
    for source in payload["rows"]:
        if not isinstance(source, dict):
            continue
        symbol = str(source.get("symbol") or "").strip()
        isin = str(source.get("isin") or "").strip().upper()
        code = str(source.get("tsetmc_ins_code") or "").strip()
        identifier = code if re.fullmatch(r"[0-9]{5,24}", code) else isin
        try:
            value = float(source.get("traded_value_rial") or 0)
            volume = float(source.get("traded_shares") or 0)
            price = float(source.get("last_price") or 0)
            day = int(source.get("trade_date") or session_date)
        except (TypeError, ValueError, OverflowError):
            continue
        if (
            not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", isin)
            or not re.fullmatch(r"(?:[0-9]{5,24}|[A-Z]{2}[A-Z0-9]{10})", identifier)
            or not symbol or identifier in seen
            or day != session_date or price <= 0 or value < 0 or volume < 0
        ):
            continue
        rows.append({
            "ins_code": identifier,
            "symbol": symbol,
            "traded_value": value,
            "traded_volume": volume,
            "last_price": price,
            "trade_date": day,
            "broker_isin": isin,
            "market_class": str(source.get("market_class") or "instrument_specific")[:40],
            "tsetmc_event_date": source.get("tsetmc_event_date"),
            "tsetmc_event_time": source.get("tsetmc_event_time"),
            "market_watch_age_seconds": source.get("market_watch_age_seconds"),
        })
        seen.add(identifier)
    return {
        "rows": rows,
        "row_count": len(rows),
        "trade_date": session_date,
        "source": "MOFID_BROKER_SESSION_QUOTES",
        "purpose": "HISTORICAL_UNIVERSE_DISCOVERY_ONLY",
    }
