"""Read-only Tehran market snapshot ingestion through GitHub OIDC.

Transfers public TSETMC market-watch quotes to the Cloudflare D1 market-feed
Worker. It never logs quote values, account data, credentials, JWTs or cookies
and never submits broker orders.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .market_data import USER_AGENT, fetch_market_watch
from .market_sessions import TEHRAN, in_runner_window, market_state
from .smart_money import _asset_class

API_BASE = "https://cdn.tsetmc.com/api"
DEFAULT_FEED_URL = "https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev"
OIDC_AUDIENCE = "mofid-broker-market-feed"
MAX_NEW_IDENTITIES_PER_RUN = 20
IDENTITY_REQUEST_DELAY_SECONDS = 0.5
QUOTE_SAMPLE_LIMITS = {
    "equity": 60,
    "fixed_income": 30,
    "gold_silver": 20,
    "agriculture": 10,
}
ISIN_PATTERN = re.compile(r"^IR[A-Z0-9]{10}$")
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.tsetmc.com/",
    "Origin": "https://www.tsetmc.com",
}


def _number(row: Mapping[str, object], *keys: str) -> float | None:
    for key in keys:
        value = row.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(str(value).replace(",", "").strip())
        except (TypeError, ValueError):
            continue
        if number >= 0 and number < float("inf"):
            return number
    return None


def _integer(row: Mapping[str, object], *keys: str) -> int | None:
    value = _number(row, *keys)
    return int(value) if value is not None else None


def _preferred_number(row: Mapping[str, object], *keys: str) -> float | None:
    """Prefer the first positive alias while preserving zero-only observations."""
    zero_seen = False
    for key in keys:
        value = row.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            parsed = float(str(value).replace(",", "").strip())
        except (TypeError, ValueError):
            continue
        if parsed != parsed or parsed in (float("inf"), float("-inf")):
            continue
        if parsed > 0:
            return parsed
        if parsed == 0:
            zero_seen = True
    return 0.0 if zero_seen else None


def valid_isin(value: object) -> bool:
    return isinstance(value, str) and bool(ISIN_PATTERN.fullmatch(value.strip().upper()))


def market_event_age_diagnostic(
    row: Mapping[str, object],
    now: datetime,
    *,
    max_age_seconds: int = 240,
    source_response_tehran_date: int | None = None,
    source_date_age_seconds: float | None = None,
) -> tuple[int | None, str | None]:
    """Return a verified event age or a non-sensitive primary rejection code.

    TSETMC's compact MarketWatch feed commonly uses dEven=0. That is an
    unknown trade date, not proof of today's date. Accept it only when the
    response Date header independently matches today's Tehran date and is
    recent; the row still has to pass the per-instrument hEven freshness gate.
    """
    if max_age_seconds < 1:
        raise ValueError("max_age_seconds must be positive")
    current = now.astimezone(TEHRAN) if now.tzinfo else now.replace(tzinfo=TEHRAN)
    trade_date = int(current.strftime("%Y%m%d"))
    event_date = _integer(row, "dEven", "trade_date")
    if event_date == 0:
        if source_response_tehran_date != trade_date:
            return None, "unknown_trade_date_source_unverified"
        try:
            source_age = float(source_date_age_seconds)
        except (TypeError, ValueError):
            return None, "source_http_date_missing_or_stale"
        if source_age < 0 or source_age > 180:
            return None, "source_http_date_missing_or_stale"
    elif event_date != trade_date:
        return None, "wrong_or_prior_trade_date"

    event_time = _integer(row, "hEven", "last_update")
    if event_time is None or event_time <= 0:
        return None, "missing_event_time"
    hhmmss = f"{event_time:06d}"
    hour, minute, second = int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:6])
    if hour > 23 or minute > 59 or second > 59:
        return None, "invalid_event_time"

    age = current.hour * 3600 + current.minute * 60 + current.second
    age -= hour * 3600 + minute * 60 + second
    if age < -12 * 3600:
        age += 24 * 3600
    elif age > 12 * 3600:
        age -= 24 * 3600
    if age < -60:
        return None, "future_event_time"
    if age > max_age_seconds:
        return None, "stale_event_over_age_limit"
    return int(round(age)), None


def market_event_age_seconds(
    row: Mapping[str, object],
    now: datetime,
    *,
    source_response_tehran_date: int | None = None,
    source_date_age_seconds: float | None = None,
) -> int | None:
    """Return a verified age for today's TSETMC event time; reject stale rows."""
    age, _reason = market_event_age_diagnostic(
        row, now, max_age_seconds=240,
        source_response_tehran_date=source_response_tehran_date,
        source_date_age_seconds=source_date_age_seconds,
    )
    return age


def market_class_is_open(row: Mapping[str, object], now: datetime) -> str | None:
    """Map the flow scanner's classes to conservative, known market calendars."""
    asset_class = _asset_class(row)
    if asset_class == "equity":
        schedule, canonical_class = "equity", "equity"
    elif asset_class in ("fixed_income", "fixed_income_fund"):
        schedule, canonical_class = "fixed_income", "fixed_income"
    elif asset_class == "gold_fund":
        schedule, canonical_class = "gold_silver", "gold_silver"
    elif asset_class == "commodity":
        name = " ".join(str(row.get(key) or "") for key in ("lva", "lvc"))
        lowered = name.replace("ي", "ی").replace("ك", "ک").casefold()
        if "زعفران" in lowered:
            # Saffron has a separate session/notice and is not included in the
            # generic non-saffron warehouse-receipt Thursday schedule.
            return None
        elif any(word in lowered for word in ("پسته", "گندم", "جو", "ذرت", "کشمش")):
            schedule, canonical_class = "agriculture", "agriculture"
        elif any(word in lowered for word in ("طلا", "سکه", "شمش", "نقره", "زر", "عیار", "مثقال", "گوهر", "کهربا", "زرفام", "gold", "silver")):
            schedule, canonical_class = "gold_silver", "gold_silver"
        else:
            # Unknown commodity instruments must not inherit another market's calendar.
            return None
    else:
        return None

    # Store canonical operational classes used by the 1h/2h/4h opportunity
    # engine, not the upstream TSETMC flow-taxonomy labels.
    return canonical_class if market_state(schedule, now) == "OPEN" else None


def identity_from_instrument_info(
    payload: object,
    ins_code: str,
    market_row: Mapping[str, object],
) -> dict | None:
    if not isinstance(payload, dict):
        return None
    info = payload.get("instrumentInfo")
    if not isinstance(info, dict):
        return None
    returned_code = str(info.get("insCode") or "").strip()
    if returned_code != str(ins_code):
        return None
    isin = str(info.get("cIsin") or "").strip().upper()
    if not valid_isin(isin):
        return None
    symbol = str(info.get("lVal18AFC") or market_row.get("lva") or "").strip()
    asset_class = _asset_class(market_row)
    if not symbol or not asset_class:
        return None
    return {
        "tsetmc_ins_code": str(ins_code),
        "isin": isin,
        "symbol": symbol[:80],
        "market_class": asset_class,
    }


def _fetch_json(url: str, timeout: float = 8.0) -> object:
    candidates = [url]
    primary_prefix = API_BASE + "/"
    if url.startswith(primary_prefix):
        candidates.append(
            "https://cdn10.tsetmc.com/api/" + url[len(primary_prefix):]
        )

    for candidate in candidates:
        try:
            request = Request(candidate, headers=HEADERS, method="GET")
            with urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError("TSETMC_HTTP_" + str(response.status))
                return json.loads(response.read(2_000_000).decode("utf-8-sig"))
        except (
            HTTPError, URLError, TimeoutError, OSError,
            UnicodeDecodeError, json.JSONDecodeError, RuntimeError,
        ):
            continue

    # Keep upstream response details out of public workflow logs.
    raise RuntimeError("TSETMC_IDENTITY_SOURCES_UNAVAILABLE")


def fetch_instrument_identity(
    ins_code: str,
    market_row: Mapping[str, object],
) -> dict | None:
    payload = _fetch_json(
        API_BASE + "/Instrument/GetInstrumentInfo/" + str(ins_code),
        timeout=8.0,
    )
    return identity_from_instrument_info(payload, ins_code, market_row)


def identity_map_from_rows(rows: object) -> dict[str, dict]:
    identities: dict[str, dict] = {}
    if not isinstance(rows, list):
        return identities
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("tsetmc_ins_code") or "").strip()
        isin = str(row.get("isin") or "").strip().upper()
        symbol = str(row.get("symbol") or "").strip()
        market_class = str(row.get("market_class") or "").strip()
        if not re.fullmatch(r"\d{5,24}", code) or not valid_isin(isin) or not symbol:
            continue
        identities[code] = {
            "tsetmc_ins_code": code,
            "isin": isin,
            "symbol": symbol,
            "market_class": market_class or "instrument_specific",
        }
    return identities


def select_fresh_open_quote_rows(
    market_rows: list[dict],
    now: datetime,
    *,
    max_age_seconds: int = 240,
    limits: Mapping[str, int] = QUOTE_SAMPLE_LIMITS,
    source_response_tehran_date: int | None = None,
    source_date_age_seconds: float | None = None,
) -> dict:
    """Select fresh, open-market price observations without the strict flow threshold.

    This path builds persistent quote history. Smart-money flow research continues
    to use select_flow_universe and its higher turnover floor independently.
    Zero turnover/volume is retained as a price observation only; downstream
    opportunity qualification still requires real turnover acceleration.
    """
    if max_age_seconds < 1:
        raise ValueError("max_age_seconds must be positive")
    grouped: dict[str, list[tuple[float, int, str, Mapping[str, object]]]] = {}
    seen_codes: set[str] = set()
    eligible_count = 0
    diagnostics = {
        "rows_received": len(market_rows),
        "non_mapping_rows": 0,
        "invalid_or_duplicate_codes": 0,
        "stale_or_invalid_event_timestamps": 0,
        "wrong_or_prior_trade_date": 0,
        "unknown_trade_date_source_unverified": 0,
        "source_http_date_missing_or_stale": 0,
        "missing_event_time": 0,
        "invalid_event_time": 0,
        "future_event_time": 0,
        "stale_event_over_age_limit": 0,
        "unsupported_asset_classes": 0,
        "markets_closed_or_unknown_hours": 0,
        "invalid_last_or_close_prices": 0,
        "missing_turnover_or_volume_fields": 0,
        "eligible_open_market_rows": 0,
    }
    for row in market_rows:
        if not isinstance(row, Mapping):
            diagnostics["non_mapping_rows"] += 1
            continue
        code = str(row.get("insCode") or row.get("ins_code") or "").strip()
        if not re.fullmatch(r"\d{5,24}", code) or code in seen_codes:
            diagnostics["invalid_or_duplicate_codes"] += 1
            continue
        seen_codes.add(code)

        # Count exactly one primary rejection reason per input row. This makes
        # empty ingests diagnosable without logging raw prices or identifiers.
        age, timestamp_reason = market_event_age_diagnostic(
            row, now, max_age_seconds=max_age_seconds,
            source_response_tehran_date=source_response_tehran_date,
            source_date_age_seconds=source_date_age_seconds,
        )
        if age is None:
            diagnostics["stale_or_invalid_event_timestamps"] += 1
            if timestamp_reason in diagnostics:
                diagnostics[timestamp_reason] += 1
            continue

        raw_asset_class = _asset_class(row)
        if raw_asset_class is None:
            diagnostics["unsupported_asset_classes"] += 1
            continue

        market_class = market_class_is_open(row, now)
        if market_class is None:
            diagnostics["markets_closed_or_unknown_hours"] += 1
            continue

        last_price = _preferred_number(row, "pdv", "pDrCotVal", "pl")
        close_price = _preferred_number(row, "pcl", "pClosing")
        if last_price is None or last_price <= 0 or close_price is None or close_price <= 0:
            diagnostics["invalid_last_or_close_prices"] += 1
            continue

        traded_value = _preferred_number(row, "qtc", "qTotCap")
        traded_shares = _preferred_number(row, "qtj", "qTotTran5J")
        if traded_value is None or traded_shares is None:
            diagnostics["missing_turnover_or_volume_fields"] += 1
            continue

        eligible_count += 1
        diagnostics["eligible_open_market_rows"] += 1
        grouped.setdefault(market_class, []).append(
            (traded_value, age, code, row)
        )

    selected: list[Mapping[str, object]] = []
    selected_by_class: dict[str, int] = {}
    for market_class, rows in grouped.items():
        budget = max(0, int(limits.get(market_class, 0)))
        ordered = sorted(rows, key=lambda item: (-item[0], item[1], item[2]))
        chosen = ordered[:budget]
        selected.extend(item[3] for item in chosen)
        selected_by_class[market_class] = len(chosen)

    return {
        "rows": selected,
        "eligible_count": eligible_count,
        "selected_count": len(selected),
        "selected_by_class": selected_by_class,
        "diagnostics": diagnostics,
    }


def build_live_quotes(
    market_rows: list[dict],
    identities: dict[str, dict],
    now: datetime,
    identity_fetcher: Callable[[str, Mapping[str, object]], dict | None] = fetch_instrument_identity,
    max_new_identities: int = MAX_NEW_IDENTITIES_PER_RUN,
    sleep_fn: Callable[[float], None] = time.sleep,
    source_response_tehran_date: int | None = None,
    source_date_age_seconds: float | None = None,
) -> dict:
    selection = select_fresh_open_quote_rows(
        market_rows,
        now,
        max_age_seconds=240,
        limits=QUOTE_SAMPLE_LIMITS,
        source_response_tehran_date=source_response_tehran_date,
        source_date_age_seconds=source_date_age_seconds,
    )
    selected_rows = selection["rows"]

    current = now.astimezone(TEHRAN) if now.tzinfo else now.replace(tzinfo=TEHRAN)
    trade_date = int(current.strftime("%Y%m%d"))
    captured_at_ms = int(current.timestamp() * 1000)
    quotes: list[dict] = []
    identity_calls = 0
    unmapped = 0
    invalid_quotes = 0

    for row in selected_rows:
        code = str(row.get("insCode") or row.get("ins_code") or "").strip()
        if not re.fullmatch(r"\d{5,24}", code):
            invalid_quotes += 1
            continue
        identity = identities.get(code)
        if identity is None and identity_calls < max_new_identities:
            if identity_calls:
                sleep_fn(IDENTITY_REQUEST_DELAY_SECONDS)
            identity_calls += 1
            try:
                identity = identity_fetcher(code, row)
            except Exception:
                identity = None
            if identity is not None:
                identities[code] = identity
        if identity is None:
            unmapped += 1
            continue

        age = market_event_age_seconds(
            row, current,
            source_response_tehran_date=source_response_tehran_date,
            source_date_age_seconds=source_date_age_seconds,
        )
        last_price = _preferred_number(row, "pdv", "pDrCotVal", "pl")
        close_price = _preferred_number(row, "pcl", "pClosing")
        traded_value = _preferred_number(row, "qtc", "qTotCap")
        traded_shares = _preferred_number(row, "qtj", "qTotTran5J")
        event_time = _integer(row, "hEven")
        symbol = str(row.get("lva") or row.get("lVal18AFC") or identity.get("symbol") or "").strip()
        asset_class = market_class_is_open(row, current)

        if (
            age is None or event_time is None or not symbol or not asset_class or
            not valid_isin(identity.get("isin")) or
            last_price is None or last_price <= 0 or
            close_price is None or close_price <= 0 or
            traded_value is None or traded_shares is None
        ):
            invalid_quotes += 1
            continue

        quotes.append({
            "isin": identity["isin"],
            "symbol": symbol[:80],
            "market_class": asset_class,
            "tsetmc_ins_code": code,
            "last_price": last_price,
            "close_price": close_price,
            "traded_value_rial": traded_value,
            "traded_shares": traded_shares,
            "best_buy_price": None,
            "best_sell_price": None,
            "tsetmc_event_date": trade_date,
            "tsetmc_event_time": event_time,
            "market_watch_age_seconds": age,
        })

    return {
        "quotes": quotes,
        "selected_count": len(selected_rows),
        "eligible_count": int(selection.get("eligible_count") or 0),
        "selected_by_class": selection.get("selected_by_class", {}),
        "selection_diagnostics": selection.get("diagnostics", {}),
        "identities_fetched": identity_calls,
        "unmapped_count": unmapped,
        "invalid_quote_count": invalid_quotes,
        "captured_at_ms": captured_at_ms,
        "trade_date": trade_date,
    }


def fetch_cached_identities(feed_url: str, timeout: float = 10.0) -> dict[str, dict]:
    request = Request(
        feed_url.rstrip("/") + "/identities?limit=1000",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        method="GET",
    )
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read(2_000_000).decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise RuntimeError("IDENTITY_CACHE_RESPONSE_INVALID")
    return identity_map_from_rows(payload["rows"])


def request_oidc_token(audience: str = OIDC_AUDIENCE) -> str:
    request_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "").strip()
    request_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "").strip()
    if not request_url or not request_token:
        raise RuntimeError("GITHUB_OIDC_ENVIRONMENT_MISSING")
    separator = "&" if "?" in request_url else "?"
    request = Request(
        request_url + separator + urlencode({"audience": audience}),
        headers={"Authorization": "Bearer " + request_token, "Accept": "application/json"},
        method="GET",
    )
    with urlopen(request, timeout=10) as response:
        payload = json.loads(response.read(200_000).decode("utf-8"))
    token = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError("GITHUB_OIDC_TOKEN_INVALID")
    return token


def post_quotes(feed_url: str, token: str, payload: dict, timeout: float = 15.0) -> dict:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    request = Request(
        feed_url.rstrip("/") + "/ingest",
        data=body,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read(500_000).decode("utf-8"))
        if response.status < 200 or response.status >= 300:
            raise RuntimeError("MARKET_FEED_INGEST_HTTP_" + str(response.status))
    if not isinstance(result, dict) or not result.get("accepted"):
        raise RuntimeError("MARKET_FEED_INGEST_NOT_ACCEPTED")
    return result


def main() -> int:
    now = datetime.now(TEHRAN)
    if not in_runner_window(now):
        print(json.dumps({"result": "OUTSIDE_TEHRAN_MARKET_RUNNER_WINDOW", "live_orders_enabled": False}))
        return 0

    feed_url = os.environ.get("MOFID_MARKET_FEED_URL", DEFAULT_FEED_URL).strip()
    snapshot = fetch_market_watch(timeout=18.0)
    market_rows = snapshot.get("rows", [])
    identities = fetch_cached_identities(feed_url)
    built = build_live_quotes(
        market_rows, identities, now,
        source_response_tehran_date=snapshot.get("source_response_tehran_date"),
        source_date_age_seconds=snapshot.get("source_date_age_seconds"),
    )

    market_watch_field_names = sorted({
        str(key)
        for row in market_rows[:10]
        if isinstance(row, Mapping)
        for key in row.keys()
    })[:100]

    if not built["quotes"]:
        print(json.dumps({
            "result": "NO_FRESH_MAPPED_QUOTES",
            "market_watch_source_host": snapshot.get("source_host"),
            "source_response_tehran_date": snapshot.get("source_response_tehran_date"),
            "source_date_age_seconds": (
                round(snapshot["source_date_age_seconds"], 2)
                if isinstance(snapshot.get("source_date_age_seconds"), (int, float))
                else None
            ),
            "market_watch_rows": snapshot.get("row_count", 0),
            "selected_rows": built["selected_count"],
            "selection_diagnostics": built["selection_diagnostics"],
            "market_watch_field_names": market_watch_field_names,
            "identities_fetched": built["identities_fetched"],
            "unmapped_rows": built["unmapped_count"],
            "invalid_rows": built["invalid_quote_count"],
            "live_orders_enabled": False,
        }))
        # During an allowed market window, no fresh mapped quotes is a real
        # collection failure, not a successful no-op. Outside-window runs
        # already exit above without contacting any source.
        return 1

    payload = {
        "schema_version": 1,
        "captured_at_ms": built["captured_at_ms"],
        "trade_date": built["trade_date"],
        "quotes": built["quotes"],
    }
    token = request_oidc_token()
    result = post_quotes(feed_url, token, payload)
    print(json.dumps({
        "result": "TSETMC_QUOTES_INGESTED",
        "market_watch_source_host": snapshot.get("source_host"),
        "source_response_tehran_date": snapshot.get("source_response_tehran_date"),
        "source_date_age_seconds": (
            round(snapshot["source_date_age_seconds"], 2)
            if isinstance(snapshot.get("source_date_age_seconds"), (int, float))
            else None
        ),
        "market_watch_rows": snapshot.get("row_count", 0),
        "eligible_rows": built["eligible_count"],
        "selected_rows": built["selected_count"],
        "identities_fetched": built["identities_fetched"],
        "unmapped_rows": built["unmapped_count"],
        "invalid_rows": built["invalid_quote_count"],
        "quotes_sent": len(built["quotes"]),
        "quotes_stored": result.get("stored_quotes"),
        "selection_diagnostics": built["selection_diagnostics"],
        "live_orders_enabled": False,
    }))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        # Never print raw HTTP bodies, tokens, credentials or market snapshots.
        print(json.dumps({"result": "TSETMC_INGEST_FAILED", "error_type": type(exc).__name__}))
        sys.exit(1)
