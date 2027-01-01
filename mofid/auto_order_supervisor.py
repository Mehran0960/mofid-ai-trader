"""Scheduled Mofid automatic-order supervisor.

The supervisor joins the public/read-only opportunity scanner, strict profile,
fresh broker snapshot, durable order ledger, and visible UI executors. It is
deliberately fail-closed: no active profile or no live arm means no broker
login and no order submission. Only bullish BUY candidates are currently
sourced; SELL is kept blocked until a verified sellable-holdings reader and a
separate exit signal are implemented.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import sys
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

from .auto_order_broker_snapshot import MofidBrokerSession
from .auto_order_online_executor import (
    OnlineExecutionAuthority,
    execute_online_order_once,
)
from .auto_order_planner import plan_candidate_order
from .auto_order_profile import AutoOrderProfile, parse_profile_config
from .auto_order_ui_executor import ExecutionAuthority, execute_offline_buy_once
from .opportunity_scan import (
    DEFAULT_FEED_URL,
    build_opportunity_report,
    fetch_opportunity_history,
)
from .market_sessions import in_runner_window, in_offline_order_window
from .order_ledger_callbacks import build_execution_callbacks
from .order_ledger_client import MofidOrderLedgerClient


TEHRAN = ZoneInfo("Asia/Tehran")
DEFAULT_LEDGER_URL = "https://mofid-order-ledger.m-hoseyni-6966.workers.dev"
MAX_CANDIDATES_PER_RUN = 12


def _safe_result(status: str, *, reason: str | None = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"status": status}
    if reason:
        result["reason_code"] = reason
    result.update(extra)
    # The output schema is intentionally limited to non-sensitive operational
    # metadata; account balances, tokens, credentials and broker payloads never
    # enter the report.
    return result


def _active_profile(
    ledger_status: Mapping[str, Any],
    profiles_response: Mapping[str, Any],
) -> AutoOrderProfile | None:
    active = ledger_status.get("active_filter_profile")
    profiles = profiles_response.get("profiles")
    if not isinstance(active, Mapping) or not isinstance(profiles, list):
        return None
    active_id = active.get("profile_id")
    active_version = active.get("version")
    matches = [
        item for item in profiles
        if isinstance(item, Mapping)
        and item.get("profile_id") == active_id
        and item.get("version") == active_version
        and item.get("status") == "ACTIVE"
    ]
    if len(matches) != 1:
        return None
    selected = matches[0]
    return parse_profile_config(
        str(selected["profile_id"]),
        selected["version"],
        str(selected.get("name") or ""),
        selected.get("config"),
    )


def candidate_for_profile(
    raw: Mapping[str, Any],
    *,
    report_observed_at: str,
) -> dict[str, Any]:
    """Convert a public watch candidate to the profile evaluator's strict shape."""
    try:
        base = datetime.fromisoformat(report_observed_at.replace("Z", "+00:00"))
        if base.tzinfo is None:
            raise ValueError
        age = float(raw.get("quote_age_seconds"))
        if age < 0:
            raise ValueError
        observed = (base.astimezone(timezone.utc) - timedelta(seconds=age)).isoformat()
    except (AttributeError, TypeError, ValueError, OverflowError):
        observed = None

    raw_metrics = {
        "score": raw.get("priority_score"),
        "daily_change_pct": raw.get("change_day_pct"),
        "one_hour_change_pct": raw.get("change_1h_pct"),
        "two_hour_change_pct": raw.get("change_2h_pct"),
        "four_hour_change_pct": raw.get("change_4h_pct"),
        "spread_pct": raw.get("spread_pct"),
        "traded_value_rial": raw.get("traded_value_rial"),
        "traded_shares": raw.get("traded_shares"),
        "relative_volume": raw.get("relative_volume"),
        "rsi": raw.get("rsi"),
        "net_edge_pct": raw.get("net_edge_pct"),
        "risk_reward": raw.get("risk_reward"),
        "volatility_pct": raw.get("volatility_pct"),
    }
    metrics = {key: value for key, value in raw_metrics.items() if value is not None}
    return {
        "symbol": str(raw.get("symbol") or "").strip(),
        "isin": str(raw.get("isin") or "").strip().upper(),
        "market_class": str(raw.get("market_class") or "").strip().lower(),
        "observed_at": observed,
        "metrics": metrics,
        "candidate_market_state": raw.get("candidate_market_state"),
        "candidate_channel_hint": raw.get("candidate_channel_hint"),
        "offline_reference_eligible": raw.get("offline_reference_eligible") is True,
        "market_trade_date": raw.get("market_trade_date"),
    }


def _intent_payload(plan: Any, candidate: Mapping[str, Any], broker: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    evidence = {
        "candidate": {
            "symbol": candidate.get("symbol"),
            "isin": candidate.get("isin"),
            "market_class": candidate.get("market_class"),
            "observed_at": candidate.get("observed_at"),
            "metrics": candidate.get("metrics"),
            "candidate_market_state": candidate.get("candidate_market_state"),
            "candidate_channel_hint": candidate.get("candidate_channel_hint"),
            "offline_reference_eligible": candidate.get("offline_reference_eligible"),
            "market_trade_date": candidate.get("market_trade_date"),
        },
        "broker": {
            "observed_at": broker.get("observed_at"),
            "market_state": broker.get("market_state"),
            "supported_channels": broker.get("supported_channels"),
            "low_allowed_price_rial": broker.get("low_allowed_price_rial"),
            "high_allowed_price_rial": broker.get("high_allowed_price_rial"),
            "price_tick_size_rial": broker.get("price_tick_size_rial"),
            "min_quantity": broker.get("min_quantity"),
            "max_quantity": broker.get("max_quantity"),
            "online_order_book_verified": broker.get("online_order_book_verified"),
            "offline_order_book_verified": broker.get("offline_order_book_verified"),
        },
        "plan": {
            "intent_id": plan.intent_id,
            "price_rial": plan.price_rial,
            "quantity": plan.quantity,
            "channel": plan.channel,
            "side": plan.side,
        },
    }
    evidence_hash = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {
        "intent_id": plan.intent_id,
        "idempotency_key": plan.idempotency_key,
        "profile_id": plan.profile_id,
        "profile_version": plan.profile_version,
        "symbol": plan.symbol,
        "isin": plan.isin,
        "side": plan.side,
        "channel": plan.channel,
        "limit_price": plan.price_rial,
        "quantity": plan.quantity,
        "strategy": "MOFID_NATIVE_INTRADAY_WATCH",
        "evidence_sha256": evidence_hash,
        "pretrade_status": "PREPARED_NOT_SUBMITTED",
        "created_at": now.astimezone(timezone.utc).isoformat(),
        "expires_at": plan.expires_at,
    }


def _block_reserved_intent(client: MofidOrderLedgerClient, intent_id: str, reason: str) -> None:
    try:
        client.transition_intent(intent_id, "BLOCKED", reason)
    except Exception:
        # A stale PREPARED intent expires automatically in the Durable Object.
        pass


def run_supervisor(
    *,
    client: Any | None = None,
    username: str | None = None,
    password: str | None = None,
    feed_url: str | None = None,
    now: datetime | None = None,
    history_fetcher: Callable[..., Mapping[str, Any]] = fetch_opportunity_history,
    report_builder: Callable[..., Mapping[str, Any]] = build_opportunity_report,
    session_factory: Callable[..., Any] = MofidBrokerSession,
) -> dict[str, Any]:
    """Run at most one broker submission. Returns only sanitized metadata."""
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None or current.utcoffset() is None:
        return _safe_result("BLOCKED", reason="CURRENT_TIME_MUST_BE_TIMEZONE_AWARE")

    selected_client = client or MofidOrderLedgerClient(
        base_url=os.environ.get("ORDER_LEDGER_BASE_URL", DEFAULT_LEDGER_URL)
    )
    try:
        ledger_status = selected_client.status()
        profiles_response = selected_client.profiles()
    except Exception as exc:
        # OrderLedgerError messages contain only fixed, sanitized service codes
        # and HTTP status; never emit URLs, headers, JWTs or response bodies.
        diagnostic_text = str(exc)
        match = __import__("re").search(
            r"([A-Z][A-Z0-9_]{2,80}(?::[A-Z0-9_]{2,80}){0,2})",
            diagnostic_text,
        )
        diagnostic_code = match.group(1) if match else (
            "OIDC_TOKEN_UNAVAILABLE"
            if "OIDC" in diagnostic_text or "GitHub Actions OIDC" in diagnostic_text
            else "LEDGER_REQUEST_FAILED"
        )
        return _safe_result(
            "BLOCKED", reason="ORDER_LEDGER_UNAVAILABLE",
            diagnostic=diagnostic_code,
            exception_type=type(exc).__name__,
        )

    if not isinstance(ledger_status, Mapping):
        return _safe_result("BLOCKED", reason="ORDER_LEDGER_STATUS_INVALID")

    continuous_mode = ledger_status.get("continuous_automation_enabled") is True
    if not continuous_mode:
        if ledger_status.get("global_kill_switch_active") is not False:
            return _safe_result("LIVE_EXECUTION_DISARMED", reason="GLOBAL_KILL_SWITCH_ACTIVE")
        if ledger_status.get("live_submission_enabled") is not True:
            return _safe_result("LIVE_EXECUTION_DISARMED", reason="LIVE_SUBMISSION_NOT_ARMED")

    try:
        profile = _active_profile(ledger_status, profiles_response)
    except Exception as exc:
        return _safe_result("BLOCKED", reason="ACTIVE_PROFILE_INVALID", diagnostic=type(exc).__name__)
    if profile is None:
        return _safe_result("NO_ACTIVE_PROFILE", reason="ACTIVATE_A_VALID_FILTER_PROFILE_FIRST")
    if profile.enabled is not True:
        return _safe_result("NO_ACTIVE_PROFILE", reason="ACTIVE_PROFILE_DISABLED")

    if not in_runner_window(current) and not in_offline_order_window(current):
        return _safe_result("OUTSIDE_MARKET_RUNNER_WINDOW", reason="NO_APPROVED_TRADING_SESSION")

    if continuous_mode:
        try:
            lease = selected_client.renew_continuous_execution_lease(
                profile.profile_id,
                profile.version,
                workflow_run_id=os.environ.get("GITHUB_RUN_ID", ""),
            )
        except Exception as exc:
            return _safe_result(
                "BLOCKED", reason="CONTINUOUS_EXECUTION_LEASE_RENEWAL_FAILED",
                diagnostic=type(exc).__name__,
            )
        if (
            not isinstance(lease, Mapping)
            or lease.get("ok") is not True
            or lease.get("continuous_automation_enabled") is not True
            or lease.get("live_submission_enabled") is not True
            or lease.get("global_kill_switch_active") is not False
        ):
            return _safe_result(
                "BLOCKED",
                reason=str(lease.get("error") or "CONTINUOUS_EXECUTION_LEASE_NOT_GRANTED")
                if isinstance(lease, Mapping) else "CONTINUOUS_EXECUTION_LEASE_RESPONSE_INVALID",
            )
        ledger_status = dict(ledger_status)
        ledger_status["live_submission_enabled"] = True
        ledger_status["global_kill_switch_active"] = False
        ledger_status["live_until"] = lease.get("live_until")

    selected_username = username if username is not None else os.environ.get("MOFID_USERNAME", "")
    selected_password = password if password is not None else os.environ.get("MOFID_PASSWORD", "")
    if not selected_username or not selected_password:
        return _safe_result("BLOCKED", reason="MOFID_CREDENTIALS_MISSING")

    try:
        history = history_fetcher(base_url=feed_url or os.environ.get("MOFID_MARKET_FEED_URL", DEFAULT_FEED_URL))
        if not isinstance(history, Mapping) or not isinstance(history.get("rows"), list):
            return _safe_result("BLOCKED", reason="OPPORTUNITY_HISTORY_INVALID")
        report = report_builder(history["rows"], now=current)
        raw_candidates = report.get("qualified_opportunities", [])
        if not isinstance(raw_candidates, list) or not raw_candidates:
            return _safe_result(
                "NO_QUALIFIED_CANDIDATES",
                reason=str(report.get("status") or "NO_FRESH_NATIVE_SIGNAL"),
            )
    except Exception as exc:
        return _safe_result(
            "BLOCKED", reason="OPPORTUNITY_SCAN_FAILED",
            diagnostic=type(exc).__name__,
        )

    report_time = report.get("observed_at_tehran")
    if not isinstance(report_time, str):
        return _safe_result("BLOCKED", reason="OPPORTUNITY_REPORT_TIMESTAMP_MISSING")

    candidates: list[dict[str, Any]] = []
    for raw in raw_candidates[:MAX_CANDIDATES_PER_RUN]:
        if not isinstance(raw, Mapping):
            continue
        candidate = candidate_for_profile(raw, report_observed_at=report_time)
        if candidate["symbol"] and candidate["isin"] and candidate["observed_at"]:
            # The opportunity scanner creates long/bullish entry candidates only.
            # No SELL signal is inferred from a BUY watchlist row.
            candidates.append(candidate)
    if not candidates:
        return _safe_result("NO_QUALIFIED_CANDIDATES", reason="NO_VALID_PROFILE_CANDIDATES")

    try:
        with session_factory(selected_username, selected_password, headless=True) as session:
            for candidate in candidates:
                try:
                    broker = session.snapshot(candidate["isin"], side="BUY", inspect_ui=True)
                except Exception:
                    continue
                if broker.get("market_class") != candidate["market_class"]:
                    continue
                plan = plan_candidate_order(profile, candidate, broker, side="BUY", now=current)
                if plan.status != "PREPARED_NOT_SUBMITTED":
                    continue

                intent = _intent_payload(plan, candidate, broker, current)
                try:
                    reserved = selected_client.reserve_intent(intent)
                except Exception:
                    return _safe_result("BLOCKED", reason="DURABLE_INTENT_RESERVATION_UNCERTAIN")
                if (
                    not isinstance(reserved, Mapping)
                    or reserved.get("ok") is not True
                    or reserved.get("duplicate") is not False
                    or reserved.get("status") != "PREPARED_NOT_SUBMITTED"
                ):
                    continue

                begin_submission, record_result = build_execution_callbacks(selected_client)
                common = {
                    "begin_submission": begin_submission,
                    "pre_submit_revalidate": session.revalidate,
                    "record_result": record_result,
                }
                if plan.channel == "offline":
                    authority = ExecutionAuthority(
                        live_submission_enabled=True,
                        global_kill_switch_active=False,
                        active_profile_matches=True,
                        broker_session_verified=broker.get("authenticated") is True,
                        order_route_verified="offline" in broker.get("supported_channels", []),
                    )
                    result = execute_offline_buy_once(
                        session.page,
                        session.broker_request_context,
                        session.bearer_token,
                        plan,
                        {
                            "low_allowed_price": broker.get("low_allowed_price_rial"),
                            "high_allowed_price": broker.get("high_allowed_price_rial"),
                            "min_quantity": broker.get("min_quantity"),
                            "max_quantity": broker.get("max_quantity"),
                            "price_tick_size": broker.get("price_tick_size_rial"),
                        },
                        session.offline_order_rows(),
                        authority,
                        **common,
                    )
                elif plan.channel == "online":
                    authority = OnlineExecutionAuthority(
                        live_submission_enabled=True,
                        global_kill_switch_active=False,
                        active_profile_matches=True,
                        broker_session_verified=broker.get("authenticated") is True,
                        order_route_verified="online" in broker.get("supported_channels", []),
                    )
                    result = execute_online_order_once(
                        session.page,
                        plan,
                        {
                            "instrument_active": broker.get("instrument_active"),
                            "asset_class": broker.get("market_class"),
                            "commission_rate": None,
                            "low_allowed_price": broker.get("low_allowed_price_rial"),
                            "high_allowed_price": broker.get("high_allowed_price_rial"),
                            "min_quantity": broker.get("min_quantity"),
                            "max_quantity": broker.get("max_quantity"),
                            "price_tick_size": broker.get("price_tick_size_rial"),
                            "sellable_quantity": broker.get("sellable_quantity"),
                            "open_sell_quantity": 0,
                            "minimum_partial_sell_order_value_rial": broker.get("minimum_partial_sell_notional_rial"),
                        },
                        session.online_order_book_report(),
                        session.catalogue_rows(),
                        authority,
                        **common,
                    )
                else:
                    _block_reserved_intent(selected_client, plan.intent_id, "UNSUPPORTED_ROUTE")
                    continue

                if result.status == "BLOCKED" and not result.submit_clicked:
                    _block_reserved_intent(selected_client, plan.intent_id, result.reason_code)
                    continue

                return _safe_result(
                    result.status,
                    reason=result.reason_code,
                    channel=plan.channel,
                    side=plan.side,
                    symbol=plan.symbol,
                    quantity=plan.quantity,
                    submit_clicked=result.submit_clicked,
                    retry_allowed=result.retry_allowed,
                    broker_order_reconciled=bool(
                        getattr(result, "broker_order_id", None)
                        or getattr(result, "broker_draft_id", None)
                    ),
                )
    except Exception as exc:
        return _safe_result(
            "BLOCKED", reason="BROKER_SESSION_OR_EXECUTION_FAILED",
            diagnostic=type(exc).__name__,
        )
    return _safe_result(
        "NO_ORDER_SUBMITTED",
        reason="NO_CANDIDATE_PASSED_ACCOUNT_AND_EXECUTION_GATES",
    )


def main() -> int:
    result = run_supervisor()
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result.get("status") not in {"BLOCKED", "UNKNOWN"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
