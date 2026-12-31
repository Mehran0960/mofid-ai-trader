"""One-shot, fail-closed submission through the visible EasyTrader ticket.

Live submit requires an explicit environment enable, an inactive kill switch,
a fresh broker order-book snapshot, a second order-book read immediately before
the final click, a caller-supplied price/account revalidation, and post-click
broker reconciliation. The final click is never retried.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Mapping, Sequence

from .autonomous_policy import AutonomousReleaseContext, evaluate_autonomous_release
from .order_execution import (
    OrderDecision,
    OrderDraft,
    OrderSubmissionUncertain,
    has_any_active_or_unknown_order_for_isin,
)
from .order_form_probe import BUY_SUBMIT, SELL_SUBMIT
from .ui_order_execution import prepare_ui_order
from .ui_order_reconciliation import normalise_label


@dataclass(frozen=True)
class UiOrderSubmissionResult:
    status: str
    broker_order_id: str | None = None
    reason: str = ""


def _raw_order_id(row: Mapping[str, object]) -> str | None:
    nested = row.get("order")
    sources = [row]
    if isinstance(nested, Mapping):
        sources.append(nested)
    for source in sources:
        for key in ("orderId", "id", "orderNumber", "orderNo", "draft_id", "draftId"):
            value = source.get(key)
            if value is not None and str(value).strip():
                return normalise_label(value)
    return None


def _order_id_set(rows: object) -> set[str] | None:
    if not isinstance(rows, list):
        return None
    result: set[str] = set()
    for item in rows:
        if not isinstance(item, Mapping):
            return None
        order_id = _raw_order_id(item)
        if not order_id or order_id in result:
            return None
        result.add(order_id)
    return result


def _live_submit_switches_open() -> bool:
    enabled = os.environ.get("MOFID_LIVE_ORDERS_ENABLED", "").strip().lower() == "true"
    kill_switch = os.environ.get("MOFID_KILL_SWITCH_ACTIVE", "true").strip().lower()
    return enabled and kill_switch == "false"


def submit_ui_order_once(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    release: AutonomousReleaseContext,
    *,
    read_open_orders: Callable[[], Sequence[Mapping[str, object]]],
    read_offline_orders: Callable[[], Sequence[Mapping[str, object]]] | None = None,
    pre_submit_revalidate: Callable[[OrderDraft, OrderDecision], bool] | None = None,
    catalogue: Sequence[Mapping[str, object]],
    reconcile: Callable[[object, Sequence[Mapping[str, object]]], dict],
    timeout_ms: int = 8_000,
    now: datetime | None = None,
) -> UiOrderSubmissionResult:
    """Submit one online limit order with two broker-order reads and reconciliation.

    pre_submit_revalidate must re-read the latest quote, daily price band,
    available cash/holdings, fee and account risk state. It runs after the
    visible form has been populated and immediately before the final click.
    """
    if release.mode != "live" or release.channel != "online":
        return UiOrderSubmissionResult("BLOCKED", reason="LIVE_ONLINE_CHANNEL_REQUIRED")
    if not _live_submit_switches_open():
        return UiOrderSubmissionResult("BLOCKED", reason="LIVE_SUBMIT_SWITCH_OFF_OR_KILL_SWITCH_ON")
    if (
        not callable(read_open_orders)
        or not callable(read_offline_orders)
        or not callable(pre_submit_revalidate)
    ):
        return UiOrderSubmissionResult(
            "BLOCKED",
            reason="ONLINE_OFFLINE_ORDER_AND_ACCOUNT_REVALIDATION_REQUIRED",
        )

    checked_at = now or datetime.now(release.now.tzinfo)
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        return UiOrderSubmissionResult("BLOCKED", reason="TIMEZONE_AWARE_SUBMIT_TIME_REQUIRED")
    if release.now.tzinfo is None or release.now.utcoffset() is None:
        return UiOrderSubmissionResult("BLOCKED", reason="TIMEZONE_AWARE_RELEASE_TIME_REQUIRED")
    elapsed = max(0.0, (checked_at - release.now).total_seconds())
    checked_release = replace(
        release,
        now=checked_at,
        quote_age_seconds=release.quote_age_seconds + elapsed,
    )
    gate = evaluate_autonomous_release(checked_release)
    if not gate.allowed:
        return UiOrderSubmissionResult("BLOCKED", reason=",".join(gate.reasons))
    if not decision.allowed or decision.quantity <= 0:
        return UiOrderSubmissionResult("BLOCKED", reason="RISK_ENGINE_BLOCKED_ORDER")
    if not draft.is_active or not draft.isin or not draft.symbol_name.strip():
        return UiOrderSubmissionResult("BLOCKED", reason="BROKER_SYMBOL_IDENTITY_NOT_VERIFIED")

    try:
        before_rows = list(read_open_orders())
        before_offline_rows = list(read_offline_orders())
    except Exception as exc:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="INITIAL_ONLINE_OR_OFFLINE_ORDER_READ_" + type(exc).__name__
        )
    before_ids = _order_id_set(before_rows)
    before_offline_ids = _order_id_set(before_offline_rows)
    if before_ids is None or before_offline_ids is None:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="INITIAL_ONLINE_OR_OFFLINE_ORDER_SCHEMA_UNCERTAIN"
        )
    if has_any_active_or_unknown_order_for_isin(
        before_rows,
        before_offline_rows,
        isin=draft.isin,
        online_list_available=True,
        offline_list_available=True,
    ):
        return UiOrderSubmissionResult(
            "BLOCKED", reason="EXISTING_OR_UNKNOWN_ONLINE_OR_OFFLINE_ORDER_FOR_SYMBOL"
        )

    try:
        prepared = prepare_ui_order(page, draft, decision, timeout_ms=timeout_ms)
    except Exception as exc:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="FORM_PREPARATION_" + type(exc).__name__
        )
    if prepared.submitted or not prepared.submit_button_ready:
        return UiOrderSubmissionResult("BLOCKED", reason="FORM_NOT_READY_FOR_ONE_SHOT")

    # Refresh the order book and account/market checks after the form is filled.
    try:
        latest_rows = list(read_open_orders())
        latest_offline_rows = list(read_offline_orders())
    except Exception as exc:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="PRE_SUBMIT_ONLINE_OR_OFFLINE_ORDER_READ_" + type(exc).__name__
        )
    latest_ids = _order_id_set(latest_rows)
    latest_offline_ids = _order_id_set(latest_offline_rows)
    if latest_ids is None or latest_offline_ids is None:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="PRE_SUBMIT_ONLINE_OR_OFFLINE_ORDER_SCHEMA_UNCERTAIN"
        )
    if latest_ids != before_ids or latest_offline_ids != before_offline_ids:
        return UiOrderSubmissionResult("BLOCKED", reason="ORDER_BOOK_CHANGED_DURING_FORM_PREPARATION")
    if has_any_active_or_unknown_order_for_isin(
        latest_rows,
        latest_offline_rows,
        isin=draft.isin,
        online_list_available=True,
        offline_list_available=True,
    ):
        return UiOrderSubmissionResult(
            "BLOCKED", reason="OPEN_ONLINE_OR_OFFLINE_ORDER_APPEARED_FOR_SYMBOL"
        )
    try:
        revalidated = pre_submit_revalidate(draft, decision)
    except Exception:
        revalidated = False
    if revalidated is not True:
        return UiOrderSubmissionResult("BLOCKED", reason="LIVE_MARKET_OR_ACCOUNT_REVALIDATION_FAILED")

    checked_at = now or datetime.now(release.now.tzinfo)
    elapsed = max(0.0, (checked_at - release.now).total_seconds())
    checked_release = replace(
        release,
        now=checked_at,
        quote_age_seconds=release.quote_age_seconds + elapsed,
    )
    gate = evaluate_autonomous_release(checked_release)
    if not gate.allowed:
        return UiOrderSubmissionResult("BLOCKED", reason=",".join(gate.reasons))

    selector = BUY_SUBMIT if draft.side.upper() == "BUY" else SELL_SUBMIT
    try:
        button = page.locator(selector)
        if button.count() != 1 or not button.first.is_visible() or not button.first.is_enabled():
            return UiOrderSubmissionResult("BLOCKED", reason="SUBMIT_CONTROL_NOT_UNIQUE")
        button.first.click(timeout=timeout_ms)
    except Exception as exc:
        raise OrderSubmissionUncertain("UI_SUBMIT_OUTCOME_UNCERTAIN_NO_RETRY") from exc

    try:
        observed = reconcile(page, catalogue)
    except Exception as exc:
        raise OrderSubmissionUncertain(
            "BROKER_RECONCILIATION_FAILED_AFTER_CLICK_NO_RETRY"
        ) from exc
    if not isinstance(observed, dict) or observed.get("status") != "ORDER_BOOK_READY":
        raise OrderSubmissionUncertain(
            "BROKER_ORDER_BOOK_UNCERTAIN_AFTER_CLICK_NO_RETRY"
        )

    matches = []
    for row in observed.get("rows", []):
        if not isinstance(row, dict):
            continue
        order_id = normalise_label(row.get("order_id"))
        if (
            order_id and order_id not in before_ids
            and normalise_label(row.get("symbol")) == normalise_label(draft.symbol_name)
            and row.get("isin") == draft.isin
            and row.get("side") == draft.side.upper()
            and row.get("quantity") == int(decision.quantity)
            and row.get("price") == int(draft.price)
            and row.get("state") in {"OPEN", "TERMINAL"}
        ):
            matches.append(row)

    if len(matches) != 1:
        raise OrderSubmissionUncertain(
            "NEW_BROKER_ORDER_NOT_UNIQUELY_VERIFIED_NO_RETRY"
        )
    return UiOrderSubmissionResult(
        "BROKER_ORDER_VISIBLE",
        broker_order_id=str(matches[0]["order_id"]),
        reason=str(matches[0].get("state") or ""),
    )
