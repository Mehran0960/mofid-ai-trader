"""New UI-only offline order executor for the automatic-order system.

The final broker write is one visible UI click. Read-only broker order-list
requests are used only for pre-submit baseline and post-submit reconciliation.
A timeout or uncertain response is never retried.
"""
from __future__ import annotations

from dataclasses import dataclass
from time import sleep
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse

from .order_form_probe import (
    BUY_PANEL, BUY_SUBMIT, FORM_SYMBOL, PRICE_INPUT, QUANTITY_INPUT,
    SEARCH_INPUT, SEARCH_ITEMS, SEARCH_MENU,
)
from .ui_offline_order_submission import (
    OfflineOrderPreparationError,
    open_offline_order_form_with_prefilled_price,
    fill_offline_quantity_without_price_change,
)
from .offline_order_probe import read_active_offline_order_rows


@dataclass(frozen=True)
class ExecutionAuthority:
    live_submission_enabled: bool
    global_kill_switch_active: bool
    active_profile_matches: bool
    broker_session_verified: bool
    order_route_verified: bool
    one_shot_order_authorized: bool = False


@dataclass(frozen=True)
class UiExecutionResult:
    status: str
    reason_code: str
    intent_id: str
    broker_draft_id: str | None = None
    submit_clicked: bool = False
    retry_allowed: bool = False


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _normalise_side(value: object) -> str:
    text = str(value or "").strip().casefold()
    if text in {"0", "buy", "خرید"}:
        return "BUY"
    if text in {"1", "sell", "فروش"}:
        return "SELL"
    return "UNKNOWN"


def _validated_baseline(rows: object) -> tuple[set[str], list[Mapping[str, Any]]]:
    if not isinstance(rows, (list, tuple)):
        raise ValueError("OFFLINE_ORDER_BASELINE_INVALID")
    ids: set[str] = set()
    clean: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("OFFLINE_ORDER_BASELINE_ROW_INVALID")
        draft_id = str(row.get("draft_id") or "").strip()
        isin = str(row.get("symbol_isin") or "").strip().upper()
        side = _normalise_side(row.get("side"))
        if not draft_id or draft_id in ids or not isin or side == "UNKNOWN":
            raise ValueError("OFFLINE_ORDER_BASELINE_INCOMPLETE")
        ids.add(draft_id)
        clean.append(row)
    return ids, clean


def _row_matches(
    row: Mapping[str, Any],
    *,
    isin: str,
    side: str,
    price_rial: int,
    quantity: int,
) -> bool:
    return (
        str(row.get("symbol_isin") or "").strip().upper() == isin
        and _normalise_side(row.get("side")) == side
        and row.get("price") == price_rial
        and row.get("volume") == quantity
    )


def execute_offline_buy_once(
    page: Any,
    request_context: Any,
    bearer_token: str,
    plan: Any,
    broker_limits: Mapping[str, int],
    baseline_rows: Sequence[Mapping[str, Any]],
    authority: ExecutionAuthority,
    *,
    begin_submission: Callable[..., bool],
    pre_submit_revalidate: Callable[[Any], bool],
    record_result: Callable[..., Any],
    timeout_ms: int = 8_000,
    reconcile_attempts: int = 8,
    reconcile_interval_seconds: float = 0.5,
    sleeper: Callable[[float], None] = sleep,
) -> UiExecutionResult:
    """Submit one pre-planned offline BUY, then reconcile exactly once.

    begin_submission must perform an atomic persistent transition from
    PREPARED_NOT_SUBMITTED to SUBMITTING. It is called immediately before the
    only submit click. If it cannot prove that transition, this function does
    not touch the final submit control.
    """
    intent_id = str(getattr(plan, "intent_id", "") or "")
    idempotency_key = str(getattr(plan, "idempotency_key", "") or "")
    if (
        getattr(plan, "status", None) != "PREPARED_NOT_SUBMITTED"
        or getattr(plan, "channel", None) != "offline"
        or getattr(plan, "side", None) != "BUY"
        or getattr(plan, "price_policy", None) not in {"broker_prefilled", "route_aware"}
        or not intent_id or not idempotency_key
        or not _positive_int(getattr(plan, "price_rial", None))
        or not _positive_int(getattr(plan, "quantity", None))
    ):
        return UiExecutionResult(
            "BLOCKED", "PLAN_NOT_SUPPORTED_BY_OFFLINE_BUY_ADAPTER",
            intent_id or "unknown",
        )

    if authority.one_shot_order_authorized is True:
        authority_valid = (
            authority.live_submission_enabled is False
            and authority.global_kill_switch_active is True
            and authority.broker_session_verified is True
            and authority.order_route_verified is True
        )
    else:
        authority_valid = (
            authority.live_submission_enabled is True
            and authority.global_kill_switch_active is False
            and authority.active_profile_matches is True
            and authority.broker_session_verified is True
            and authority.order_route_verified is True
        )
    if not authority_valid:
        return UiExecutionResult(
            "BLOCKED", "LIVE_EXECUTION_AUTHORITY_NOT_VERIFIED", intent_id
        )
    if (
        not callable(begin_submission)
        or not callable(pre_submit_revalidate)
        or not callable(record_result)
    ):
        return UiExecutionResult(
            "BLOCKED", "PERSISTENT_EXECUTION_LEDGER_CALLBACKS_REQUIRED", intent_id
        )
    if (urlparse(str(getattr(page, "url", ""))).hostname or "").lower() != "d.easytrader.ir":
        return UiExecutionResult("BLOCKED", "UNEXPECTED_EASYTRADER_HOST", intent_id)
    if not isinstance(broker_limits, Mapping):
        return UiExecutionResult("BLOCKED", "BROKER_LIMITS_MISSING", intent_id)

    try:
        before_ids, before_rows = _validated_baseline(baseline_rows)
    except ValueError as exc:
        return UiExecutionResult("BLOCKED", str(exc), intent_id)

    expected_isin = str(getattr(plan, "isin", "") or "").strip().upper()
    if not expected_isin:
        return UiExecutionResult("BLOCKED", "BROKER_ISIN_MISSING", intent_id)
    if any(
        str(row.get("symbol_isin") or "").strip().upper() == expected_isin
        and _normalise_side(row.get("side")) == "BUY"
        for row in before_rows
    ):
        return UiExecutionResult("BLOCKED", "ACTIVE_OFFLINE_BUY_ALREADY_EXISTS", intent_id)

    required_limit_fields = (
        "low_allowed_price", "high_allowed_price", "min_quantity",
        "max_quantity", "price_tick_size",
    )
    if any(not _positive_int(broker_limits.get(key)) for key in required_limit_fields):
        return UiExecutionResult("BLOCKED", "BROKER_PRICE_OR_LOT_LIMITS_INCOMPLETE", intent_id)
    if not (
        int(broker_limits["min_quantity"])
        <= int(plan.quantity)
        <= int(broker_limits["max_quantity"])
    ):
        return UiExecutionResult("BLOCKED", "QUANTITY_OUTSIDE_BROKER_LIMITS", intent_id)

    try:
        submit_selector, prefetched_price = open_offline_order_form_with_prefilled_price(
            page,
            side="BUY",
            symbol_name=str(plan.symbol),
            timeout_ms=timeout_ms,
        )
        if prefetched_price != int(plan.price_rial):
            return UiExecutionResult(
                "BLOCKED", "BROKER_PREFILLED_PRICE_CHANGED_REPLAN_REQUIRED", intent_id
            )
        if not (
            int(broker_limits["low_allowed_price"])
            <= prefetched_price
            <= int(broker_limits["high_allowed_price"])
        ):
            return UiExecutionResult("BLOCKED", "PREFILLED_PRICE_OUTSIDE_BROKER_BAND", intent_id)
        tick = int(broker_limits["price_tick_size"])
        if prefetched_price % tick:
            return UiExecutionResult("BLOCKED", "PREFILLED_PRICE_TICK_MISMATCH", intent_id)

        selected_submit = fill_offline_quantity_without_price_change(
            page,
            price_rial=prefetched_price,
            quantity_value=int(plan.quantity),
            low_allowed_price=int(broker_limits["low_allowed_price"]),
            high_allowed_price=int(broker_limits["high_allowed_price"]),
            min_quantity=int(broker_limits["min_quantity"]),
            max_quantity=int(broker_limits["max_quantity"]),
            price_tick_size=tick,
            timeout_ms=timeout_ms,
        )
        if selected_submit != submit_selector or selected_submit != BUY_SUBMIT:
            return UiExecutionResult("BLOCKED", "OFFLINE_BUY_SUBMIT_CONTROL_MISMATCH", intent_id)
        submit = page.locator(selected_submit)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            return UiExecutionResult("BLOCKED", "OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE", intent_id)
        actual_price = page.locator(PRICE_INPUT)
        actual_quantity = page.locator(QUANTITY_INPUT)
        if actual_price.count() != 1 or actual_quantity.count() != 1:
            return UiExecutionResult("BLOCKED", "OFFLINE_ORDER_FIELDS_NOT_UNIQUE", intent_id)
        if (
            int("".join(ch for ch in actual_price.first.input_value() if ch.isdigit())) != prefetched_price
            or int("".join(ch for ch in actual_quantity.first.input_value() if ch.isdigit())) != int(plan.quantity)
        ):
            return UiExecutionResult("BLOCKED", "FINAL_ORDER_FORM_VALUE_MISMATCH", intent_id)
    except (OfflineOrderPreparationError, ValueError):
        return UiExecutionResult("BLOCKED", "OFFLINE_ORDER_FORM_PREPARATION_FAILED", intent_id)
    except Exception:
        return UiExecutionResult("BLOCKED", "OFFLINE_ORDER_FORM_PREPARATION_UNCERTAIN", intent_id)

    # Re-read fresh cash, both broker order books, exact instrument state and
    # quote/order limits after the ticket is filled, immediately before reservation.
    try:
        if pre_submit_revalidate(plan) is not True:
            return UiExecutionResult("BLOCKED", "PRE_SUBMIT_REVALIDATION_REJECTED", intent_id)
    except Exception:
        return UiExecutionResult("BLOCKED", "PRE_SUBMIT_REVALIDATION_UNCERTAIN", intent_id)

    # Durable reservation is the last gate before the broker write.
    try:
        if begin_submission(intent_id, idempotency_key, plan) is not True:
            return UiExecutionResult("BLOCKED", "DURABLE_SUBMISSION_RESERVATION_REJECTED", intent_id)
    except Exception:
        return UiExecutionResult("BLOCKED", "DURABLE_SUBMISSION_RESERVATION_UNCERTAIN", intent_id)

    # Exactly one click. Any exception after this point is an unknown outcome;
    # never retry because the broker may have accepted the order.
    try:
        submit.first.click(timeout=timeout_ms)
    except Exception:
        try:
            record_result(intent_id, "UNKNOWN", "SUBMIT_CLICK_OUTCOME_UNCERTAIN")
        except Exception:
            pass
        return UiExecutionResult(
            "UNKNOWN", "SUBMIT_CLICK_OUTCOME_UNCERTAIN", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    match_rows: list[Mapping[str, Any]] = []
    for attempt in range(max(1, int(reconcile_attempts))):
        try:
            current_rows = read_active_offline_order_rows(request_context, bearer_token)
            current_ids, current_clean = _validated_baseline(current_rows)
            new_rows = [
                row for row in current_clean
                if str(row.get("draft_id") or "").strip() not in before_ids
            ]
            match_rows = [
                row for row in new_rows
                if _row_matches(
                    row,
                    isin=expected_isin,
                    side="BUY",
                    price_rial=int(plan.price_rial),
                    quantity=int(plan.quantity),
                )
            ]
            # A matching row is conclusive only when its order ID is new and unique.
            if len(match_rows) == 1:
                break
            if len(match_rows) > 1:
                break
        except Exception:
            # A failed read does not justify another submit click.
            pass
        if attempt + 1 < max(1, int(reconcile_attempts)):
            sleeper(max(0.0, float(reconcile_interval_seconds)))

    if len(match_rows) != 1:
        try:
            record_result(intent_id, "UNKNOWN", "BROKER_ORDER_RECONCILIATION_NOT_UNIQUE")
        except Exception:
            pass
        return UiExecutionResult(
            "UNKNOWN", "BROKER_ORDER_RECONCILIATION_NOT_UNIQUE", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    draft_id = str(match_rows[0].get("draft_id") or "").strip()
    if not draft_id:
        try:
            record_result(intent_id, "UNKNOWN", "BROKER_DRAFT_ID_MISSING")
        except Exception:
            pass
        return UiExecutionResult(
            "UNKNOWN", "BROKER_DRAFT_ID_MISSING", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    try:
        record_result(
            intent_id, "ACKNOWLEDGED", "BROKER_OFFLINE_DRAFT_RECONCILED", draft_id
        )
    except Exception:
        return UiExecutionResult(
            "ACKNOWLEDGED_LEDGER_UPDATE_PENDING", "BROKER_DRAFT_FOUND_LEDGER_UPDATE_FAILED",
            intent_id, broker_draft_id=draft_id, submit_clicked=True, retry_allowed=False,
        )
    return UiExecutionResult(
        "ACKNOWLEDGED", "BROKER_OFFLINE_DRAFT_RECONCILED",
        intent_id, broker_draft_id=draft_id, submit_clicked=True, retry_allowed=False,
    )
