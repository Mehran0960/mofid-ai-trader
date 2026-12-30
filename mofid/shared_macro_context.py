"""Read-only adapter for the shared cross-asset intelligence hub.

The adapter exposes verified news, market regime, calendar and descriptive
event-study context to Mofid research reports. It never emits trade instructions
and deliberately treats AI event interpretation as optional.
"""
from __future__ import annotations

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from typing import Callable
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev"
MAX_CONTEXT_AGE_MS = 30 * 60_000
MAX_FUTURE_SKEW_MS = 5 * 60_000


def _text(value: object, limit: int = 240) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _epoch(value: object) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def _count(value: object, minimum: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return minimum
    return max(minimum, number)


def _safe_http_url(value: object) -> str:
    text = _text(value, 600)
    parsed = urlparse(text)
    return text if parsed.scheme in {"http", "https"} and parsed.netloc else ""



def _positive_number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 and number < float("inf") else None


def _normalize_local_market_references(value: object, *, now_ms: int) -> dict:
    raw = value if isinstance(value, dict) else {}
    status = raw.get("status")
    if status not in {"READY", "PARTIAL", "STALE", "UNAVAILABLE"}:
        status = "UNAVAILABLE"
    captured = _epoch(raw.get("captured_at_ms"))
    age = max(0, now_ms - captured) if captured else None

    fiat = []
    for row in (raw.get("fiat") if isinstance(raw.get("fiat"), list) else [])[:8]:
        if not isinstance(row, dict):
            continue
        url = _safe_http_url(row.get("canonical_url"))
        code = _text(row.get("code"), 12).upper()
        buy, sell = _positive_number(row.get("buy_toman")), _positive_number(row.get("sell_toman"))
        if code not in {"USD", "EUR", "AED", "GBP", "TRY"} or not url or not (buy or sell):
            continue
        fiat.append({"code": code, "name": _text(row.get("name"), 100),
                     "buy_toman": buy, "sell_toman": sell,
                     "change": _text(row.get("change"), 20), "canonical_url": url})

    gold = []
    for row in (raw.get("gold") if isinstance(raw.get("gold"), list) else [])[:8]:
        if not isinstance(row, dict):
            continue
        url = _safe_http_url(row.get("canonical_url"))
        code = _text(row.get("code"), 20).upper()
        buy, sell = _positive_number(row.get("buy_toman")), _positive_number(row.get("sell_toman"))
        if code not in {"EMAMI", "AZADI", "GOLD_GRAM", "NIM", "ROB"} or not url or not (buy or sell):
            continue
        gold.append({"code": code, "name": _text(row.get("name"), 100),
                     "category": _text(row.get("category"), 20),
                     "buy_toman": buy, "sell_toman": sell,
                     "change": _text(row.get("change"), 20), "canonical_url": url})

    crypto = []
    for row in (raw.get("crypto") if isinstance(raw.get("crypto"), list) else [])[:8]:
        if not isinstance(row, dict):
            continue
        url = _safe_http_url(row.get("canonical_url"))
        code = _text(row.get("code"), 12).upper()
        toman, usd = _positive_number(row.get("toman_price")), _positive_number(row.get("usd_price"))
        if code not in {"USDT", "BTC", "ETH", "SOL", "XRP", "DOGE"} or not url or not (toman or usd):
            continue
        crypto.append({"code": code, "name": _text(row.get("name"), 80),
                       "toman_price": toman, "usd_price": usd,
                       "change_24h_pct": row.get("change_24h_pct") if isinstance(row.get("change_24h_pct"), (int, float)) else None,
                       "change_7d_pct": row.get("change_7d_pct") if isinstance(row.get("change_7d_pct"), (int, float)) else None,
                       "is_stale": row.get("is_stale") is True,
                       "updated_at": _text(row.get("updated_at"), 40), "canonical_url": url})

    return {"provider": "Arzbin", "status": status, "captured_at_ms": captured,
            "age_ms": age, "indicative_only": True, "affects_trade_direction": False,
            "fiat": fiat, "gold": gold, "crypto": crypto}



def _normalize_crypto_derivatives(value: object, *, now_ms: int) -> dict:
    unavailable = {
        "provider": "Gate.io API v4 public USDT perpetual futures",
        "status": "UNAVAILABLE",
        "captured_at_ms": None,
        "age_ms": None,
        "markets": [],
        "research_only": True,
        "affects_trade_direction": False,
        "order_authorized": False,
        "live_trading_enabled": False,
    }
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        return unavailable
    if value.get("provider") != "Gate.io API v4 public USDT perpetual futures":
        return unavailable
    captured = _epoch(value.get("captured_at_ms"))
    if captured is None or captured > now_ms + MAX_FUTURE_SKEW_MS:
        return unavailable
    age = max(0, now_ms - captured)
    if age > 20 * 60_000:
        return {**unavailable, "status": "STALE", "captured_at_ms": captured, "age_ms": age}
    status = value.get("status")
    if status not in {"READY", "PARTIAL", "UNAVAILABLE"}:
        return unavailable

    markets = []
    raw_markets = value.get("markets")
    if isinstance(raw_markets, list):
        for row in raw_markets[:8]:
            if not isinstance(row, dict):
                continue
            symbol = _text(row.get("symbol"), 20).upper()
            if symbol not in {"BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"}:
                continue
            checks = row.get("checks") if isinstance(row.get("checks"), dict) else {}
            observed = row.get("observed_at_ms") if isinstance(row.get("observed_at_ms"), dict) else {}
            markets.append({
                "symbol": symbol,
                "status": row.get("status") if row.get("status") in {"READY", "PARTIAL"} else "PARTIAL",
                "funding_rate": _finite_number(row.get("funding_rate")),
                "mark_index_basis_bps": _finite_number(row.get("mark_index_basis_bps")),
                "open_interest_contracts": _positive_number(row.get("open_interest_contracts")),
                "open_interest_value_usd": _positive_number(row.get("open_interest_value_usd")),
                "taker_long_size": _positive_number(row.get("taker_long_size")),
                "taker_short_size": _positive_number(row.get("taker_short_size")),
                "open_interest_value_1h_change_pct": _finite_number(row.get("open_interest_value_1h_change_pct")),
                "taker_buy_sell_ratio": _positive_number(row.get("taker_buy_sell_ratio")),
                "checks": {
                    "premium": checks.get("ticker") is True,
                    "open_interest": checks.get("ticker") is True,
                    "taker": checks.get("takerTrades") is True,
                    "oi_history": checks.get("openInterestHistory") is True,
                },
                "observed_at_ms": {
                    "premium": _epoch(observed.get("ticker")),
                    "open_interest": _epoch(observed.get("open_interest_history")),
                    "taker_ratio": _epoch(observed.get("latest_trade")),
                },
            })
    if status == "READY" and not any(row["status"] == "READY" for row in markets):
        status = "PARTIAL"
    return {
        "provider": "Gate.io API v4 public USDT perpetual futures",
        "status": status,
        "captured_at_ms": captured,
        "age_ms": age,
        "markets": markets,
        "research_only": True,
        "affects_trade_direction": False,
        "order_authorized": False,
        "live_trading_enabled": False,
    }


def _finite_number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def unavailable_shared_macro_context(reason: str) -> dict:
    return {
        "status": "UNAVAILABLE",
        "reason": _text(reason, 120) or "shared_context_unavailable",
        "captured_at": None,
        "age_ms": None,
        "global_regime": "UNCONFIRMED",
        "analysis_status": "UNAVAILABLE",
        "analysis_available": False,
        "source_health": {"fresh_primary": 0, "fresh_aggregated": 0, "successful": 0},
        "recent_headlines": [],
        "upcoming_events": [],
        "events": [],
        "historical_event_study": None,
        "local_market_references": {"provider": "Arzbin", "status": "UNAVAILABLE", "indicative_only": True, "affects_trade_direction": False, "fiat": [], "gold": [], "crypto": []},
        "crypto_derivatives": {"provider": "Gate.io API v4 public USDT perpetual futures", "status": "UNAVAILABLE", "captured_at_ms": None, "age_ms": None, "markets": [], "research_only": True, "affects_trade_direction": False, "order_authorized": False, "live_trading_enabled": False},
        "research_only": True,
        "affects_trade_direction": False,
        "order_authorized": False,
        "live_trading_enabled": False,
    }


def normalize_shared_macro_context(payload: object, *, now_ms: int | None = None) -> dict:
    """Validate the shared Worker payload and return a compact safe annotation."""
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    if now <= 0 or not isinstance(payload, dict):
        return unavailable_shared_macro_context("invalid_clock_or_payload")
    if payload.get("schema_version") != 1 or payload.get("service") != "mofid-cross-asset-watch":
        return unavailable_shared_macro_context("shared_context_schema_rejected")

    authority = payload.get("decision_authority")
    if not isinstance(authority, dict) or not (
        authority.get("buy_sell_instruction") is None
        and authority.get("order_authorized") is False
        and authority.get("live_orders_enabled") is False
        and authority.get("probability") is None
    ):
        return unavailable_shared_macro_context("shared_context_authority_rejected")

    captured = _epoch(payload.get("as_of_ms"))
    if captured is None:
        return unavailable_shared_macro_context("shared_context_timestamp_missing")
    raw_age = now - captured
    if raw_age < -MAX_FUTURE_SKEW_MS:
        return unavailable_shared_macro_context("shared_context_timestamp_in_future")
    age = max(0, raw_age)

    freshness = payload.get("freshness")
    freshness = freshness if isinstance(freshness, dict) else {}
    checks = freshness.get("quality_checks")
    checks = checks if isinstance(checks, dict) else {}
    # AI interpretation is intentionally supplemental. Primary news, live
    # quotes, calendar and independent source health are the core evidence.
    core_keys = ("monitor", "quotes", "news", "calendar", "primary_sources")
    core_fresh = all(checks.get(key) is True for key in core_keys)
    ready = (
        payload.get("status") == "RESEARCH_CONTEXT_READY"
        and age <= MAX_CONTEXT_AGE_MS
        and core_fresh
    )
    market = payload.get("market_regime")
    market = market if isinstance(market, dict) else {}
    event_analysis = payload.get("event_analysis")
    event_analysis = event_analysis if isinstance(event_analysis, dict) else None
    ai_status = _text(freshness.get("ai_analysis_status"), 40) or (
        "OK" if checks.get("ai") is True and event_analysis is not None else "NOT_AVAILABLE"
    )
    ai_available = checks.get("ai") is True and event_analysis is not None

    headlines = []
    for row in (payload.get("recent_headlines") or [])[:8]:
        if not isinstance(row, dict):
            continue
        url = _safe_http_url(row.get("url"))
        title = _text(row.get("title"), 220)
        if title and url:
            headlines.append({
                "title": title,
                "source": _text(row.get("source"), 100),
                "url": url,
                "published_at_ms": _epoch(row.get("published_at_ms")),
                "captured_at_ms": _epoch(row.get("captured_at_ms")),
            })

    calendar = payload.get("calendar")
    calendar = calendar if isinstance(calendar, dict) else {}
    upcoming = []
    for event in (calendar.get("upcoming_events") or [])[:8]:
        if not isinstance(event, dict):
            continue
        name = _text(event.get("event_name"), 160)
        date = _text(event.get("scheduled_date"), 20)
        if name and date:
            upcoming.append({
                "name": name,
                "category": _text(event.get("event_category"), 40) or "OTHER",
                "country": _text(event.get("country_code"), 8),
                "scheduled_date": date,
                "scheduled_at_ms": _epoch(event.get("scheduled_at_ms")),
                "time_zone": _text(event.get("time_zone"), 60),
                "time_precision": _text(event.get("time_precision"), 20) or "DATE_ONLY",
            })

    events = []
    if ai_available:
        for event in (event_analysis.get("events") or [])[:4]:
            if isinstance(event, dict):
                title = _text(event.get("headline"), 220)
                if title:
                    events.append({
                        "headline": title,
                        "category": _text(event.get("category"), 40),
                        "horizon": _text(event.get("horizon"), 30),
                        "evidence_status": _text(event.get("evidence_status"), 50) or "UNCONFIRMED",
                        "impact_status": _text(event.get("impact_status"), 70) or "HYPOTHESIS_ONLY_NOT_MARKET_CONFIRMED",
                    })

    source_summary = payload.get("freshness") or {}
    study = payload.get("historical_event_study")
    study_summary = None
    if isinstance(study, dict):
        study_summary = {
            "status": _text(study.get("status"), 40) or "INSUFFICIENT_SAMPLE",
            "generated_at_ms": _epoch(study.get("generated_at_ms")),
            "age_ms": _epoch(study.get("age_ms")),
            "lookback_days": _count(study.get("lookback_days")),
            "eligible_event_count": _count(study.get("eligible_event_count")),
            "independently_corroborated_event_count": _count(study.get("independently_corroborated_event_count")),
            "market_observation_count": _count(study.get("market_observation_count")),
            "minimum_sample_size": _count(study.get("minimum_sample_size"), 2) or 20,
            "forecast_authorized": False,
            "trade_authority": False,
        }

    return {
        "status": "RESEARCH_CONTEXT_READY" if ready else "DEGRADED",
        "reason": None if ready else (
            "context_stale" if age > MAX_CONTEXT_AGE_MS else
            "central_core_quality_checks_not_fresh" if not core_fresh else
            "central_context_degraded"
        ),
        "captured_at": _text(payload.get("as_of"), 40),
        "age_ms": age,
        "global_regime": (_text(market.get("direction"), 24) or "UNCONFIRMED") if ready else "UNCONFIRMED",
        "market_regime_status": _text(market.get("status"), 40),
        "summary_fa": _text(event_analysis.get("summary_fa"), 700) if ai_available else "",
        "analysis_status": ai_status,
        "analysis_available": ai_available,
        "core_quality_checks": {key: checks.get(key) is True for key in core_keys},
        "source_health": {
            "fresh_primary": _count(source_summary.get("fresh_primary_source_count")),
            "fresh_aggregated": _count(source_summary.get("fresh_aggregated_source_count")),
            "successful": _count(source_summary.get("successful_source_count")),
        },
        "recent_headlines": headlines,
        "upcoming_events": upcoming,
        "events": events,
        "historical_event_study": study_summary,
        "local_market_references": _normalize_local_market_references(payload.get("local_market_references"), now_ms=now),
        "crypto_derivatives": _normalize_crypto_derivatives(payload.get("crypto_derivatives"), now_ms=now),
        "research_only": True,
        "affects_trade_direction": False,
        "order_authorized": False,
        "live_trading_enabled": False,
    }


def fetch_shared_macro_context(
    *,
    base_url: str | None = None,
    timeout: float = 5.0,
    now_ms: int | None = None,
    opener: Callable = urlopen,
) -> dict:
    """Fetch the shared read-only endpoint. Failures never stop the Mofid scan."""
    base = (base_url or os.environ.get("MOFID_SHARED_MACRO_CONTEXT_URL") or DEFAULT_BASE_URL).rstrip("/")
    request = Request(
        base + "/shared-trading-context",
        headers={"Accept": "application/json", "User-Agent": "MofidSharedMacroAdapter/1.0"},
        method="GET",
    )
    try:
        with opener(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(1_500_000)
        if status != 200:
            return unavailable_shared_macro_context("shared_context_http_" + str(status))
        payload = json.loads(body.decode("utf-8-sig"))
    except HTTPError as exc:
        return unavailable_shared_macro_context("shared_context_http_" + str(exc.code))
    except (URLError, TimeoutError, OSError):
        return unavailable_shared_macro_context("shared_context_network_error")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return unavailable_shared_macro_context("shared_context_invalid_json")
    except Exception:
        return unavailable_shared_macro_context("shared_context_fetch_failed")
    try:
        return normalize_shared_macro_context(payload, now_ms=now_ms)
    except Exception:
        return unavailable_shared_macro_context("shared_context_normalization_failed")
