"""One-click online order executor for the automatic Mofid engine.

This adapter prepares only the visible EasyTrader ticket, explicitly verifies
the online tab, reserves the intent in the durable ledger, clicks once, and
reconciles one unique broker order ID from the visible order book.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from time import sleep
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from .order_execution import OrderDecision, OrderDraft
from .order_form_probe import (
    BUY_SUBMIT, SELL_SUBMIT, FORM_SYMBOL, PRICE_INPUT, QUANTITY_INPUT,
)
from .ui_order_execution import prepare_ui_order, UiOrderPreparationError
from .ui_order_reconciliation import inspect_visible_order_book, OrderBookInspectionError


@dataclass(frozen=True)
class OnlineExecutionAuthority:
    live_submission_enabled: bool
    global_kill_switch_active: bool
    active_profile_matches: bool
    broker_session_verified: bool
    order_route_verified: bool
    one_shot_order_authorized: bool = False


@dataclass(frozen=True)
class OnlineExecutionResult:
    status: str
    reason_code: str
    intent_id: str
    broker_order_id: str | None = None
    submit_clicked: bool = False
    retry_allowed: bool = False


DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _digits(value: object) -> str:
    return "".join(
        char for char in str(value or "").translate(DIGIT_TRANSLATION)
        if char.isdigit()
    )


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _validate_order_book(report: object) -> tuple[set[str], list[Mapping[str, Any]]]:
    if not isinstance(report, Mapping) or report.get("status") != "ORDER_BOOK_READY":
        raise ValueError("ONLINE_ORDER_BOOK_NOT_VERIFIED")
    if report.get("unknown_count") != 0:
        raise ValueError("ONLINE_ORDER_BOOK_CONTAINS_UNKNOWN_ROWS")
    rows = report.get("rows")
    if not isinstance(rows, list):
        raise ValueError("ONLINE_ORDER_BOOK_ROWS_INVALID")
    ids: set[str] = set()
    clean: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("ONLINE_ORDER_BOOK_ROW_INVALID")
        order_id = str(row.get("order_id") or "").strip()
        isin = str(row.get("isin") or "").strip().upper()
        side = str(row.get("side") or "").strip().upper()
        state = str(row.get("state") or "").strip().upper()
        price = row.get("price")
        quantity = row.get("quantity")
        if (
            not order_id or order_id in ids or not isin
            or side not in {"BUY", "SELL"}
            or state not in {"OPEN", "TERMINAL"}
            or not _positive_int(price)
            or not _positive_int(quantity)
        ):
            raise ValueError("ONLINE_ORDER_BOOK_ROW_IDENTITY_UNCERTAIN")
        ids.add(order_id)
        clean.append(row)
    return ids, clean


def _ensure_online_tab(page, side: str, timeout_ms: int) -> None:
    selector = f"button.order-form-{side.lower()}-tab"

    def find_online_tab():
        tabs = page.locator(selector)
        found = []
        for index in range(tabs.count()):
            tab = tabs.nth(index)
            try:
                if (
                    tab.is_visible()
                    and (tab.inner_text(timeout=1_000) or "").strip() == "عادی"
                ):
                    found.append(tab)
            except Exception:
                continue
        return found

    tabs = find_online_tab()
    if len(tabs) != 1:
        raise ValueError(
            "ONLINE_TAB_AMBIGUOUS" if tabs else "ONLINE_TAB_NOT_FOUND"
        )
    active_class = str(tabs[0].get_attribute("class") or "")
    if "active" not in active_class.split():
        tabs[0].click(timeout=timeout_ms)
        page.wait_for_timeout(250)

    confirmed = find_online_tab()
    if len(confirmed) != 1:
        raise ValueError("ONLINE_TAB_RECHECK_FAILED")
    active_class = str(confirmed[0].get_attribute("class") or "")
    if "active" not in active_class.split():
        raise ValueError("ONLINE_TAB_NOT_ACTIVE")


def execute_online_order_once(
    page: Any,
    plan: Any,
    broker_limits: Mapping[str, Any],
    baseline_report: Mapping[str, Any],
    catalogue: list[Mapping[str, object]],
    authority: OnlineExecutionAuthority,
    *,
    begin_submission: Callable[..., bool],
    pre_submit_revalidate: Callable[[Any], bool],
    record_result: Callable[..., Any],
    timeout_ms: int = 8_000,
    reconcile_attempts: int = 8,
    reconcile_interval_seconds: float = 0.5,
    sleeper: Callable[[float], None] = sleep,
) -> OnlineExecutionResult:
    """Execute one online BUY or SELL through the visible UI only.

    The caller must implement pre_submit_revalidate using fresh read-only
    broker cash/holdings, online+offline order lists, exact instrument state
    and current limits. Missing callback or uncertain data always blocks.
    """
    intent_id = str(getattr(plan, "intent_id", "") or "")
    idempotency_key = str(getattr(plan, "idempotency_key", "") or "")
    side = str(getattr(plan, "side", "") or "").strip().upper()
    if (
        getattr(plan, "status", None) != "PREPARED_NOT_SUBMITTED"
        or getattr(plan, "channel", None) != "online"
        or side not in {"BUY", "SELL"}
        or not intent_id or not idempotency_key
        or not _positive_int(getattr(plan, "price_rial", None))
        or not _positive_int(getattr(plan, "quantity", None))
    ):
        return OnlineExecutionResult(
            "BLOCKED", "PLAN_NOT_SUPPORTED_BY_ONLINE_ADAPTER", intent_id or "unknown"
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
        return OnlineExecutionResult(
            "BLOCKED", "LIVE_EXECUTION_AUTHORITY_NOT_VERIFIED", intent_id
        )
    if not all(callable(item) for item in (
        begin_submission, pre_submit_revalidate, record_result
    )):
        return OnlineExecutionResult(
            "BLOCKED", "PERSISTENT_EXECUTION_AND_REVALIDATION_CALLBACKS_REQUIRED", intent_id
        )
    if (urlparse(str(getattr(page, "url", ""))).hostname or "").lower() != "d.easytrader.ir":
        return OnlineExecutionResult("BLOCKED", "UNEXPECTED_EASYTRADER_HOST", intent_id)
    if not isinstance(broker_limits, Mapping) or broker_limits.get("instrument_active") is not True:
        return OnlineExecutionResult("BLOCKED", "BROKER_INSTRUMENT_NOT_VERIFIED_ACTIVE", intent_id)

    try:
        before_ids, before_rows = _validate_order_book(baseline_report)
    except ValueError as exc:
        return OnlineExecutionResult("BLOCKED", str(exc), intent_id)

    isin = str(getattr(plan, "isin", "") or "").strip().upper()
    symbol = str(getattr(plan, "symbol", "") or "").strip()
    if not isin or not symbol:
        return OnlineExecutionResult("BLOCKED", "BROKER_INSTRUMENT_IDENTITY_MISSING", intent_id)
    if any(
        str(row.get("isin") or "").strip().upper() == isin
        and str(row.get("state") or "").upper() == "OPEN"
        for row in before_rows
    ):
        return OnlineExecutionResult("BLOCKED", "ACTIVE_ONLINE_ORDER_ALREADY_EXISTS_FOR_ISIN", intent_id)

    required = (
        "low_allowed_price", "high_allowed_price", "min_quantity",
        "max_quantity", "price_tick_size",
    )
    if any(not _positive_int(broker_limits.get(field)) for field in required):
        return OnlineExecutionResult("BLOCKED", "BROKER_PRICE_OR_LOT_LIMITS_INCOMPLETE", intent_id)
    low = int(broker_limits["low_allowed_price"])
    high = int(broker_limits["high_allowed_price"])
    tick = int(broker_limits["price_tick_size"])
    minimum = int(broker_limits["min_quantity"])
    maximum = int(broker_limits["max_quantity"])
    price = int(plan.price_rial)
    quantity = int(plan.quantity)
    if high < low or maximum < minimum:
        return OnlineExecutionResult("BLOCKED", "BROKER_PRICE_OR_LOT_LIMITS_INVALID", intent_id)
    if not low <= price <= high or price % tick:
        return OnlineExecutionResult("BLOCKED", "ORDER_PRICE_OUTSIDE_BROKER_LIMITS", intent_id)
    if not minimum <= quantity <= maximum:
        return OnlineExecutionResult("BLOCKED", "ORDER_QUANTITY_OUTSIDE_BROKER_LIMITS", intent_id)

    if side == "SELL":
        sellable = broker_limits.get("sellable_quantity")
        open_sells = broker_limits.get("open_sell_quantity", 0)
        minimum_partial = broker_limits.get("minimum_partial_sell_order_value_rial", 5_000_000)
        if (
            not isinstance(sellable, int) or isinstance(sellable, bool) or sellable < 0
            or not isinstance(open_sells, int) or isinstance(open_sells, bool) or open_sells < 0
            or not isinstance(minimum_partial, int) or isinstance(minimum_partial, bool) or minimum_partial <= 0
        ):
            return OnlineExecutionResult("BLOCKED", "SELLABLE_HOLDING_OR_PARTIAL_MINIMUM_UNVERIFIED", intent_id)
        available_to_sell = max(0, sellable - open_sells)
        if quantity > available_to_sell:
            return OnlineExecutionResult("BLOCKED", "SELLABLE_HOLDING_AFTER_OPEN_SELLS_INSUFFICIENT", intent_id)
        if price * quantity < minimum_partial and quantity != available_to_sell:
            return OnlineExecutionResult("BLOCKED", "PARTIAL_SELL_BELOW_MINIMUM_FULL_EXIT_REQUIRED", intent_id)

    asset_class = str(broker_limits.get("asset_class") or "").strip()
    if not asset_class:
        return OnlineExecutionResult("BLOCKED", "BROKER_ASSET_CLASS_UNVERIFIED", intent_id)
    commission = broker_limits.get("commission_rate")
    if commission is not None:
        if isinstance(commission, bool) or not isinstance(commission, (int, float)) or not isfinite(float(commission)):
            return OnlineExecutionResult("BLOCKED", "BROKER_COMMISSION_RATE_INVALID", intent_id)

    draft = OrderDraft(
        side=side,
        isin=isin,
        symbol_name=symbol,
        asset_class=asset_class,
        price=price,
        stop_price=None,
        commission_rate=float(commission) if commission is not None else None,
        low_allowed_price=low,
        high_allowed_price=high,
        min_quantity=minimum,
        max_quantity=maximum,
        requested_quantity=quantity,
        is_active=True,
        available_holding_quantity=int(broker_limits.get("sellable_quantity") or 0),
        open_sell_quantity=int(broker_limits.get("open_sell_quantity") or 0),
    )
    decision = OrderDecision(
        allowed=True,
        reason="AUTO_ORDER_PLANNER_APPROVED",
        quantity=quantity,
        notional_rial=price * quantity,
        max_loss_rial=0,
    )

    try:
        preserve_prefilled_price = getattr(plan, "price_policy", None) == "broker_prefilled"
        prepared = prepare_ui_order(
            page, draft, decision, timeout_ms=timeout_ms,
            preserve_prefilled_price=preserve_prefilled_price,
        )
        if getattr(prepared, "submitted", False) is not False:
            return OnlineExecutionResult("BLOCKED", "PREPARATION_HELPER_MUST_NOT_SUBMIT", intent_id)
        _ensure_online_tab(page, side, timeout_ms)

        header = page.locator(FORM_SYMBOL)
        if header.count() != 1 or symbol not in header.first.inner_text(timeout=timeout_ms).strip():
            return OnlineExecutionResult("BLOCKED", "ONLINE_TICKET_SYMBOL_MISMATCH", intent_id)

        price_field = page.locator(PRICE_INPUT)
        quantity_field = page.locator(QUANTITY_INPUT)
        if (
            price_field.count() != 1 or quantity_field.count() != 1
            or not price_field.first.is_visible() or not quantity_field.first.is_visible()
        ):
            return OnlineExecutionResult("BLOCKED", "ONLINE_TICKET_FIELDS_NOT_UNIQUE", intent_id)
        if not preserve_prefilled_price:
            price_field.first.fill(str(price))
        quantity_field.first.fill(str(quantity))
        if _digits(price_field.first.input_value()) != str(price):
            return OnlineExecutionResult("BLOCKED", "ONLINE_PRICE_FIELD_VALUE_MISMATCH", intent_id)
        if _digits(quantity_field.first.input_value()) != str(quantity):
            return OnlineExecutionResult("BLOCKED", "ONLINE_QUANTITY_FIELD_VALUE_MISMATCH", intent_id)

        submit_selector = BUY_SUBMIT if side == "BUY" else SELL_SUBMIT
        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            return OnlineExecutionResult("BLOCKED", "ONLINE_SUBMIT_CONTROL_NOT_READY", intent_id)
    except UiOrderPreparationError:
        return OnlineExecutionResult("BLOCKED", "ONLINE_ORDER_FORM_PREPARATION_FAILED", intent_id)
    except Exception:
        return OnlineExecutionResult("BLOCKED", "ONLINE_ORDER_FORM_PREPARATION_UNCERTAIN", intent_id)

    try:
        if pre_submit_revalidate(plan) is not True:
            return OnlineExecutionResult("BLOCKED", "PRE_SUBMIT_REVALIDATION_REJECTED", intent_id)
    except Exception:
        return OnlineExecutionResult("BLOCKED", "PRE_SUBMIT_REVALIDATION_UNCERTAIN", intent_id)

    try:
        if begin_submission(intent_id, idempotency_key, plan) is not True:
            return OnlineExecutionResult("BLOCKED", "DURABLE_SUBMISSION_RESERVATION_REJECTED", intent_id)
    except Exception:
        return OnlineExecutionResult("BLOCKED", "DURABLE_SUBMISSION_RESERVATION_UNCERTAIN", intent_id)

    try:
        submit.first.click(timeout=timeout_ms)
    except Exception:
        try:
            record_result(intent_id, "UNKNOWN", "ONLINE_SUBMIT_CLICK_OUTCOME_UNCERTAIN")
        except Exception:
            pass
        return OnlineExecutionResult(
            "UNKNOWN", "ONLINE_SUBMIT_CLICK_OUTCOME_UNCERTAIN", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    matched: list[Mapping[str, Any]] = []
    for attempt in range(max(1, int(reconcile_attempts))):
        try:
            report = inspect_visible_order_book(page, catalogue, timeout_ms=timeout_ms)
            current_ids, current_rows = _validate_order_book(report)
            new_rows = [
                row for row in current_rows
                if str(row.get("order_id") or "").strip() not in before_ids
            ]
            matched = [
                row for row in new_rows
                if str(row.get("isin") or "").strip().upper() == isin
                and str(row.get("side") or "").strip().upper() == side
                and row.get("price") == price
                and row.get("quantity") == quantity
            ]
            if len(matched) >= 1:
                break
        except (OrderBookInspectionError, ValueError, Exception):
            pass
        if attempt + 1 < max(1, int(reconcile_attempts)):
            sleeper(max(0.0, float(reconcile_interval_seconds)))

    if len(matched) != 1:
        try:
            record_result(intent_id, "UNKNOWN", "ONLINE_ORDER_RECONCILIATION_NOT_UNIQUE")
        except Exception:
            pass
        return OnlineExecutionResult(
            "UNKNOWN", "ONLINE_ORDER_RECONCILIATION_NOT_UNIQUE", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    broker_order_id = str(matched[0].get("order_id") or "").strip()
    if not broker_order_id:
        try:
            record_result(intent_id, "UNKNOWN", "ONLINE_BROKER_ORDER_ID_MISSING")
        except Exception:
            pass
        return OnlineExecutionResult(
            "UNKNOWN", "ONLINE_BROKER_ORDER_ID_MISSING", intent_id,
            submit_clicked=True, retry_allowed=False,
        )

    try:
        record_result(
            intent_id, "ACKNOWLEDGED", "BROKER_ONLINE_ORDER_RECONCILED", broker_order_id
        )
    except Exception:
        return OnlineExecutionResult(
            "ACKNOWLEDGED_LEDGER_UPDATE_PENDING", "BROKER_ORDER_FOUND_LEDGER_UPDATE_FAILED",
            intent_id, broker_order_id=broker_order_id, submit_clicked=True, retry_allowed=False,
        )
    return OnlineExecutionResult(
        "ACKNOWLEDGED", "BROKER_ONLINE_ORDER_RECONCILED",
        intent_id, broker_order_id=broker_order_id, submit_clicked=True, retry_allowed=False,
    )
