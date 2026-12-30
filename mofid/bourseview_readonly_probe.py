"""Independent read-only diagnostic for Mofid's public Bourse View market gateway.

This probe is deliberately isolated from the primary TSETMC ingest and from all
trading/Paper decision paths. It records only counts, schema-field names,
endpoint status and timestamp diagnostics; it never records prices or account data.
An unavailable or undocumented source is reported as DEGRADED and never blocks
the main market-data pipeline.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://bv.emofid.com/gateway"
MAX_BODY_BYTES = 6_000_000
MAX_SAMPLE_SYMBOLS = 5
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
TIMESTAMP_FIELDS = (
    "lastTradeTime", "last_trade_time", "tradeTime", "hEven",
    "dEven", "capturedAt", "captured_at", "updatedAt", "updated_at",
)


class ProbeUnavailable(RuntimeError):
    """Sanitized diagnostic error; never contains response bodies or prices."""


def build_accept_info(epoch_ms: int) -> str:
    """Build the public Bourse View gateway's time-derived request header."""
    if not isinstance(epoch_ms, int) or isinstance(epoch_ms, bool) or epoch_ms <= 0:
        raise ValueError("epoch_ms must be a positive integer")
    return f"{epoch_ms * 4564567}.3094776426"


def parse_epoch_ms(payload: object, raw_text: str = "") -> int | None:
    """Parse the gateway epoch response without assuming a single JSON shape."""
    values = [payload, raw_text.strip()]
    if isinstance(payload, dict):
        values.extend(payload.get(key) for key in ("epoch", "epoch_ms", "timestamp", "serverTime"))
        values.extend(payload.get(key) for key in ("data", "result"))
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and 1_000_000_000_000 <= int(value) <= 9_999_999_999_999:
            return int(value)
        if isinstance(value, str):
            token = value.strip().strip('"')
            if token.isdigit():
                number = int(token)
                if 1_000_000_000_000 <= number <= 9_999_999_999_999:
                    return number
    return None


def extract_rows(payload: object) -> list[dict]:
    """Normalize common JSON list wrappers while refusing ambiguous structures."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    preferred = (
        "stockTickers", "symbolLatest", "stocksQuotes", "marketEtf",
        "result", "data", "items", "rows",
    )
    for key in preferred:
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    candidate_lists = [
        value for value in payload.values()
        if isinstance(value, list) and (not value or isinstance(value[0], dict))
    ]
    if len(candidate_lists) == 1:
        return candidate_lists[0]
    return []


def select_sample_isins(tickers: list[dict], limit: int = MAX_SAMPLE_SYMBOLS) -> list[str]:
    """Select a tiny bounded sample of ordinary stock ISINs; no raw identifiers leave the probe."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_SAMPLE_SYMBOLS:
        raise ValueError("limit outside safe probe bounds")
    selected: list[str] = []
    for row in tickers:
        if not isinstance(row, dict):
            continue
        instrument_type = str(row.get("t") or row.get("type") or "").casefold()
        isin = str(row.get("i") or row.get("isin") or "").strip().upper()
        if not ISIN_RE.fullmatch(isin):
            continue
        if instrument_type and instrument_type not in {"commonstock", "stock", "سهام", "1", "equity"}:
            continue
        if isin not in selected:
            selected.append(isin)
        if len(selected) >= limit:
            break
    return selected


def select_sample_etf_isins(etfs: list[dict], limit: int = 2) -> list[str]:
    """Select a tiny bounded sample of public ETF ISINs without exposing identifiers."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 5:
        raise ValueError("limit outside safe ETF probe bounds")
    selected: list[str] = []
    for row in etfs:
        if not isinstance(row, dict):
            continue
        isin = str(row.get("isin") or row.get("i") or "").strip().upper()
        if not ISIN_RE.fullmatch(isin) or isin in selected:
            continue
        selected.append(isin)
        if len(selected) >= limit:
            break
    return selected


def timestamp_field_names(rows: list[dict]) -> list[str]:
    keys: set[str] = set()
    for row in rows:
        for field in TIMESTAMP_FIELDS:
            if row.get(field) not in (None, ""):
                keys.add(field)
    return sorted(keys)


def _request_json(path: str, *, epoch_ms: int, params: dict | None = None, timeout: float = 10.0):
    url = BASE_URL + path
    if params:
        url += "?" + urlencode(params)
    headers = {
        "User-Agent": CHROME_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
        "Referer": "https://bv.emofid.com/market",
        "Origin": "https://bv.emofid.com",
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "cache-control": "no-cache",
        "accept-info": build_accept_info(epoch_ms),
    }
    request = Request(url, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            body = response.read(MAX_BODY_BYTES + 1)
    except HTTPError as exc:
        raise ProbeUnavailable(f"HTTP_{int(exc.code)}") from None
    except (URLError, TimeoutError, OSError):
        raise ProbeUnavailable("NETWORK_OR_TIMEOUT") from None
    if len(body) > MAX_BODY_BYTES:
        raise ProbeUnavailable("BODY_TOO_LARGE")
    if status != 200:
        raise ProbeUnavailable(f"HTTP_{status}")
    try:
        text = body.decode("utf-8-sig")
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProbeUnavailable("NON_JSON_RESPONSE") from None
    return payload, text


def run_probe(*, now_ms: int | None = None) -> dict:
    """Run one bounded public-data probe; never raises for upstream availability."""
    local_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    report = {
        "schema_version": 1,
        "probe": "MOFID_BOURSEVIEW_PUBLIC_READ_ONLY",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "DEGRADED",
        "research_only": True,
        "live_orders_enabled": False,
        "order_authorized": False,
        "account_data_read": False,
        "orders_submitted": False,
        "funds_moved": False,
        "endpoint_status": {},
        "ticker_count": 0,
        "sample_symbol_count": 0,
        "latest_quote_row_count": 0,
        "detailed_quote_row_count": 0,
        "etf_count": 0,
        "etf_sample_count": 0,
        "etf_type_counts": {},
        "history_endpoint_status": "NOT_ATTEMPTED",
        "history_count": 0,
        "history_latest_date": None,
        "history_time_encoding": None,
        "timestamp_fields": [],
        "freshness_verified": False,
        "freshness_reason": "SOURCE_TIMESTAMP_SEMANTICS_NOT_YET_VALIDATED",
        "errors": [],
    }

    try:
        epoch_payload, epoch_text = _request_json("/epoch", epoch_ms=local_ms)
        server_epoch_ms = parse_epoch_ms(epoch_payload, epoch_text)
        report["endpoint_status"]["epoch"] = "OK"
        if server_epoch_ms is not None:
            report["server_epoch_ms"] = server_epoch_ms
            report["server_clock_skew_ms"] = server_epoch_ms - local_ms
            request_epoch = server_epoch_ms
        else:
            report["server_epoch_ms"] = None
            report["server_clock_skew_ms"] = None
            request_epoch = local_ms
            report["errors"].append("EPOCH_RESPONSE_UNRECOGNIZED")
    except ProbeUnavailable as exc:
        report["endpoint_status"]["epoch"] = str(exc)
        report["errors"].append("EPOCH_UNAVAILABLE")
        return report

    try:
        ticker_payload, _ = _request_json("/stockTickers", epoch_ms=request_epoch)
        tickers = extract_rows(ticker_payload)
        report["endpoint_status"]["stockTickers"] = "OK" if tickers else "EMPTY_OR_UNRECOGNIZED"
        report["ticker_count"] = len(tickers)
        sample_isins = select_sample_isins(tickers)
        report["sample_symbol_count"] = len(sample_isins)
        if not sample_isins:
            report["errors"].append("NO_VALID_SAMPLE_ISINS")
            return report
    except ProbeUnavailable as exc:
        report["endpoint_status"]["stockTickers"] = str(exc)
        report["errors"].append("TICKER_CATALOG_UNAVAILABLE")
        return report

    try:
        quote_payload, _ = _request_json(
            "/symbolLatest",
            epoch_ms=request_epoch,
            params={"isin": ",".join(sample_isins)},
        )
        quotes = extract_rows(quote_payload)
        report["endpoint_status"]["symbolLatest"] = "OK" if quotes else "EMPTY_OR_UNRECOGNIZED"
        report["latest_quote_row_count"] = len(quotes)
        report["latest_quote_fields"] = sorted({
            key for row in quotes for key in row.keys()
            if key not in {"isin", "tickerFA", "tickerNameFA"}
        })[:60]
        report["timestamp_fields"] = timestamp_field_names(quotes)
    except ProbeUnavailable as exc:
        report["endpoint_status"]["symbolLatest"] = str(exc)
        report["errors"].append("LATEST_QUOTES_UNAVAILABLE")

    # A detailed quote is sampled separately because its published schema may
    # include a source event-time field absent from the compact market-wide API.
    try:
        detail_payload, _ = _request_json(
            "/stocksQuotes",
            epoch_ms=request_epoch,
            params={"isin": sample_isins[0]},
        )
        detail_rows = extract_rows(detail_payload)
        report["endpoint_status"]["stocksQuotes"] = "OK" if detail_rows else "EMPTY_OR_UNRECOGNIZED"
        report["detailed_quote_row_count"] = len(detail_rows)
        report["detailed_quote_fields"] = sorted({
            key for row in detail_rows for key in row.keys()
        })[:80]
        report["timestamp_fields"] = sorted(
            set(report["timestamp_fields"]) | set(timestamp_field_names(detail_rows))
        )
    except ProbeUnavailable as exc:
        report["endpoint_status"]["stocksQuotes"] = str(exc)
        report["errors"].append("DETAILED_QUOTE_UNAVAILABLE")


    # ETF catalogue and daily candles are read-only research fallbacks. The
    # diagnostic exposes counts/date only; prices and ISINs stay in memory.
    try:
        etf_payload, _ = _request_json("/marketEtf", epoch_ms=request_epoch)
        etfs = extract_rows(etf_payload)
        report["endpoint_status"]["marketEtf"] = "OK" if etfs else "EMPTY_OR_UNRECOGNIZED"
        report["etf_count"] = len(etfs)
        type_counts: dict[str, int] = {}
        for row in etfs:
            kind = str(row.get("type") or "unknown").strip().casefold()[:40]
            type_counts[kind or "unknown"] = type_counts.get(kind or "unknown", 0) + 1
        report["etf_type_counts"] = dict(sorted(type_counts.items())[:20])
        sample_etfs = select_sample_etf_isins(etfs)
        report["etf_sample_count"] = len(sample_etfs)
        report["history_endpoint_status"] = "NO_VALID_SAMPLE_ETF"
        if sample_etfs:
            to_time = int(request_epoch // 1000)
            from_time = max(0, to_time - 45 * 86400)
            report["history_endpoint_status"] = "NO_VALID_CANDLES"
            for etf_isin in sample_etfs:
                try:
                    history_payload, _ = _request_json(
                        "/quotes/history",
                        epoch_ms=request_epoch,
                        params={
                            "symbol": etf_isin,
                            "resolution": "1D",
                            "from_time": str(from_time),
                            "to_time": str(to_time),
                            "adjusted": "true",
                        },
                        timeout=15.0,
                    )
                except ProbeUnavailable as exc:
                    report["history_endpoint_status"] = str(exc)
                    continue
                if not isinstance(history_payload, dict) or history_payload.get("s") != "ok":
                    report["history_endpoint_status"] = "NO_DATA"
                    continue
                times = history_payload.get("t")
                closes = history_payload.get("c")
                if not isinstance(times, list) or not isinstance(closes, list):
                    report["history_endpoint_status"] = "INVALID_CANDLE_SHAPE"
                    continue
                valid_times = []
                for timestamp, close in zip(times, closes):
                    try:
                        timestamp_seconds = int(timestamp)
                        close_value = float(close)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if timestamp_seconds > 0 and close_value > 0:
                        valid_times.append(timestamp_seconds)
                if not valid_times:
                    report["history_endpoint_status"] = "NO_VALID_CANDLES"
                    continue
                latest_time = max(valid_times)
                report["history_endpoint_status"] = "OK"
                report["history_count"] = len(valid_times)
                report["history_latest_date"] = datetime.fromtimestamp(
                    latest_time, ZoneInfo("Asia/Tehran")
                ).strftime("%Y-%m-%d")
                report["history_time_encoding"] = "UNIX_EPOCH_SECONDS"
                break
    except ProbeUnavailable as exc:
        report["endpoint_status"]["marketEtf"] = str(exc)
        report["history_endpoint_status"] = "NOT_ATTEMPTED"
        report["errors"].append("ETF_LIST_UNAVAILABLE")

    # Presence alone is not freshness proof. Keep the primary pipeline closed
    # until the timestamp's calendar, timezone, and event semantics are validated.
    if (
        report["endpoint_status"].get("symbolLatest") == "OK"
        and report["latest_quote_row_count"] > 0
        and report["timestamp_fields"]
    ):
        report["freshness_reason"] = "TIMESTAMP_FIELD_PRESENT_BUT_SEMANTICS_UNVERIFIED"

    if (
        report["endpoint_status"].get("symbolLatest") == "OK"
        and report["latest_quote_row_count"] > 0
    ):
        report["status"] = "READ_ONLY_DATA_AVAILABLE_UNQUALIFIED"
    return report


if __name__ == "__main__":
    print(json.dumps(run_probe(), ensure_ascii=False, indent=2))
