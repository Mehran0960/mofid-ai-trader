"""One-shot AYAR offline BUY registration using Mofid's prefilled ticket price.

This action creates exactly one broker offline order after an explicit,
workflow-dispatch confirmation. It does not choose or overwrite the price:
the broker-populated visible price field is read and retained. The workflow
has no schedule, blocks reruns, checks T+0 cash and duplicate orders, and
reconciles one new broker order ID after a single final click. It never retries
an uncertain submission and deliberately does not cancel the order.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from playwright.sync_api import sync_playwright

from .ayar_offline_draft import MAX_BUDGET_TOMAN, size_ayar_draft
from .manual_offline_order import (
    API_BASE,
    _broker_headers,
    _is_buy_side,
    _login_and_capture_token,
    _positive_number,
    _read_money,
    _read_symbol_catalogue,
    available_buying_power_rial,
    validate_offline_baseline,
)
from .offline_order_probe import read_active_offline_order_rows
from .order_execution import OrderSubmissionUncertain
from .order_form_probe import PRICE_INPUT, QUANTITY_INPUT
from .ui_offline_order_submission import (
    OfflineOrderPreparationError,
    _parse_ui_positive_integer,
    fill_offline_quantity_without_price_change,
    open_offline_order_form_with_prefilled_price,
)

APP_HOST = "d.easytrader.ir"
EXPECTED_CONFIRMATION = "REGISTER_ONE_AYAR_OFFLINE_TEST_ORDER"


@dataclass(frozen=True)
class AyarOfflineSubmissionResult:
    draft_id: str
    price_rial: int
    quantity: int
    notional_rial: int
    required_cash_rial: int


def _read_ayar_order_constraints(context, token: str, isin: str) -> dict[str, int | None]:
    """Read broker limits only; intentionally ignore all bid/last/close price fields."""
    response = context.request.post(
        API_BASE + "/symbols/api/marketdata/v2",
        data=json.dumps([isin]),
        headers={**_broker_headers(token), "Content-Type": "application/json"},
        timeout=15_000,
    )
    if int(response.status) != 200:
        raise RuntimeError("BROKER_ORDER_LIMITS_HTTP_" + str(response.status))
    payload = response.json()
    rows = payload if isinstance(payload, list) else (
        payload.get("marketData") if isinstance(payload, Mapping) else None
    )
    if not isinstance(rows, list):
        raise RuntimeError("BROKER_ORDER_LIMITS_SCHEMA_INVALID")
    matches = [
        row for row in rows
        if isinstance(row, Mapping)
        and str(row.get("symbolIsin") or "").strip().upper() == isin.upper()
    ]
    if len(matches) != 1:
        raise RuntimeError("AYAR_ORDER_LIMITS_NOT_UNIQUE")
    row = matches[0]
    low = _positive_number(row.get("lowAllowedPrice"))
    high = _positive_number(row.get("highAllowedPrice"))
    minimum = _positive_number(row.get("minValidBuyVolume"))
    maximum = _positive_number(row.get("maxValidBuyVolume"))
    if None in (low, high, minimum, maximum):
        raise RuntimeError("BROKER_ORDER_LIMIT_FIELDS_UNAVAILABLE")
    tick = _positive_number(row.get("priceTickSize"))
    return {
        "low_allowed_price": int(low),
        "high_allowed_price": int(high),
        "min_quantity": int(minimum),
        "max_quantity": int(maximum),
        "price_tick_size": int(tick) if tick else None,
    }


def _has_active_ayar_buy(rows: object, isin: str) -> bool:
    if not isinstance(rows, list):
        raise RuntimeError("OFFLINE_ORDER_BASELINE_INVALID")
    for row in rows:
        if not isinstance(row, Mapping):
            raise RuntimeError("OFFLINE_ORDER_BASELINE_ROW_INVALID")
        if (
            str(row.get("symbol_isin") or "").strip().upper() == isin.upper()
            and _is_buy_side(row.get("side"))
        ):
            return True
    return False


def submit_ayar_offline_order_once(
    page,
    *,
    isin: str,
    symbol_name: str,
    budget_toman: int,
    buying_power_rial: int,
    constraints: Mapping[str, int | None],
    before_rows: list[dict[str, Any]],
    pre_submit_validate: Callable[[int, int, int], bool],
    reconcile: Callable[[], list[dict[str, Any]]],
) -> AyarOfflineSubmissionResult:
    """Prepare from the visible broker price, submit exactly once, then reconcile."""
    if not re.fullmatch(r"IR[A-Z0-9]{10}", str(isin or "").upper()):
        raise RuntimeError("AYAR_ISIN_INVALID")
    before_ids = validate_offline_baseline(before_rows, isin)
    if _has_active_ayar_buy(before_rows, isin):
        raise RuntimeError("ACTIVE_AYAR_BUY_ORDER_ALREADY_EXISTS")

    submit_selector, prefilled_price = open_offline_order_form_with_prefilled_price(
        page,
        side="BUY",
        symbol_name=symbol_name,
        timeout_ms=10_000,
    )
    required_fields = (
        "low_allowed_price", "high_allowed_price", "min_quantity", "max_quantity"
    )
    if any(constraints.get(name) is None for name in required_fields):
        raise RuntimeError("BROKER_ORDER_LIMIT_FIELDS_UNAVAILABLE")
    quantity, notional, required_cash = size_ayar_draft(
        budget_toman=budget_toman,
        price_rial=prefilled_price,
        buying_power_rial=buying_power_rial,
        low_allowed_price=int(constraints["low_allowed_price"]),
        high_allowed_price=int(constraints["high_allowed_price"]),
        min_quantity=int(constraints["min_quantity"]),
        max_quantity=int(constraints["max_quantity"]),
        price_tick_size=(
            int(constraints["price_tick_size"])
            if constraints.get("price_tick_size") is not None else None
        ),
    )
    submit_selector = fill_offline_quantity_without_price_change(
        page,
        price_rial=prefilled_price,
        quantity_value=quantity,
        low_allowed_price=int(constraints["low_allowed_price"]),
        high_allowed_price=int(constraints["high_allowed_price"]),
        min_quantity=int(constraints["min_quantity"]),
        max_quantity=int(constraints["max_quantity"]),
        price_tick_size=(
            int(constraints["price_tick_size"])
            if constraints.get("price_tick_size") is not None else None
        ),
        timeout_ms=10_000,
    )

    # Re-check the exact visible values immediately before the final click.
    try:
        visible_price = _parse_ui_positive_integer(
            page.locator(PRICE_INPUT).first.input_value(),
            error_code="BROKER_PREFILLED_PRICE_UNAVAILABLE",
        )
        visible_quantity = _parse_ui_positive_integer(
            page.locator(QUANTITY_INPUT).first.input_value(),
            error_code="OFFLINE_QUANTITY_VALUE_INVALID",
        )
    except Exception as exc:
        raise RuntimeError("OFFLINE_TICKET_VALUE_RECHECK_FAILED") from exc
    if visible_price != prefilled_price or visible_quantity != quantity:
        raise RuntimeError("OFFLINE_TICKET_VALUE_CHANGED_BEFORE_SUBMIT")

    try:
        validated = pre_submit_validate(prefilled_price, quantity, required_cash)
    except Exception:
        validated = False
    if validated is not True:
        raise RuntimeError("OFFLINE_PRE_SUBMIT_REVALIDATION_FAILED")

    # A click exception is ambiguous: do not retry. The broker may have accepted it.
    try:
        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            raise RuntimeError("OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE")
        submit.first.click(timeout=10_000)
    except Exception as exc:
        raise OrderSubmissionUncertain("OFFLINE_SUBMIT_OUTCOME_UNCERTAIN_DO_NOT_RERUN") from exc

    try:
        observed = reconcile()
    except Exception as exc:
        raise OrderSubmissionUncertain(
            "OFFLINE_ORDER_RECONCILIATION_FAILED_AFTER_CLICK_DO_NOT_RERUN"
        ) from exc
    if not isinstance(observed, list):
        raise OrderSubmissionUncertain("OFFLINE_ORDER_LIST_INVALID_AFTER_CLICK_DO_NOT_RERUN")

    matches = []
    for row in observed:
        if not isinstance(row, Mapping):
            continue
        draft_id = str(row.get("draft_id") or "").strip()
        if (
            draft_id
            and draft_id not in before_ids
            and str(row.get("symbol_isin") or "").strip().upper() == isin.upper()
            and _is_buy_side(row.get("side"))
            and row.get("volume") == quantity
            and row.get("price") == prefilled_price
        ):
            matches.append(row)

    if len(matches) != 1:
        raise OrderSubmissionUncertain(
            "NEW_OFFLINE_AYAR_ORDER_NOT_UNIQUELY_VERIFIED_DO_NOT_RERUN"
        )
    return AyarOfflineSubmissionResult(
        draft_id=str(matches[0]["draft_id"]),
        price_rial=prefilled_price,
        quantity=quantity,
        notional_rial=notional,
        required_cash_rial=required_cash,
    )


def emit(code: str, exit_code: int = 0, *, submit_attempted: bool = False) -> int:
    print("RESULT=" + code)
    print("FINAL_SUBMIT_CLICKED=" + str(submit_attempted).lower())
    if code == "BROKER_OFFLINE_ORDER_VERIFIED":
        print("BROKER_ORDER_CREATED=true")
    elif submit_attempted:
        print("BROKER_ORDER_CREATED=unknown")
    else:
        print("BROKER_ORDER_CREATED=false")
    print("PRIVATE_VALUES_LOGGED=false")
    return exit_code


def main() -> int:
    if os.environ.get("MOFID_ORDER_CONFIRMATION_PHRASE", "").strip() != EXPECTED_CONFIRMATION:
        return emit("EXACT_ORDER_CONFIRMATION_PHRASE_REQUIRED", 2)
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() != "true":
        return emit("GITHUB_ACTIONS_RUNTIME_REQUIRED", 3)
    if os.environ.get("GITHUB_ACTOR", "").strip() != "Mehran0960":
        return emit("UNTRUSTED_GITHUB_ACTOR_BLOCKED", 4)
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() != "1":
        return emit("RERUN_BLOCKED_TO_PREVENT_DUPLICATE_ORDER", 5)
    if os.environ.get("GITHUB_REF", "") != "refs/heads/main":
        return emit("UNTRUSTED_BRANCH_BLOCKED", 6)

    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit("MOFID_LIVE_SECRETS_MISSING", 5)
    try:
        budget_toman = int(os.environ.get(
            "MOFID_AYAR_OFFLINE_BUDGET_TOMAN", str(MAX_BUDGET_TOMAN)
        ))
        if budget_toman <= 0 or budget_toman > MAX_BUDGET_TOMAN:
            return emit("BUDGET_OVER_CAP_OR_INVALID", 6)
    except (TypeError, ValueError):
        return emit("BUDGET_OVER_CAP_OR_INVALID", 6)

    submit_attempted = False
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                page = context.new_page()
                page.set_default_timeout(15_000)

                token, _offline_access = _login_and_capture_token(page, username, password)
                symbol = _read_symbol_catalogue(context, token)
                isin = str(symbol["broker_symbol_isin"]).strip().upper()
                symbol_name = str(symbol["broker_symbol_name"]).strip()
                constraints = _read_ayar_order_constraints(context, token, isin)
                initial_cash = available_buying_power_rial(_read_money(context, token))
                before_rows = read_active_offline_order_rows(context.request, token)
                before_ids = validate_offline_baseline(before_rows, isin)
                if _has_active_ayar_buy(before_rows, isin):
                    return emit("ACTIVE_AYAR_BUY_ORDER_ALREADY_EXISTS", 8)

                def pre_submit_validate(price: int, quantity: int, required: int) -> bool:
                    latest_cash = available_buying_power_rial(_read_money(context, token))
                    if latest_cash < required:
                        return False
                    latest_limits = _read_ayar_order_constraints(context, token, isin)
                    low = int(latest_limits["low_allowed_price"] or 0)
                    high = int(latest_limits["high_allowed_price"] or 0)
                    minimum = int(latest_limits["min_quantity"] or 0)
                    maximum = int(latest_limits["max_quantity"] or 0)
                    latest_tick = latest_limits["price_tick_size"]
                    if (
                        low <= 0 or high < low or not low <= price <= high
                        or minimum <= 0 or not minimum <= quantity <= maximum
                        or (latest_tick is not None and (
                            int(latest_tick) <= 0 or price % int(latest_tick)
                        ))
                    ):
                        return False
                    latest_rows = read_active_offline_order_rows(context.request, token)
                    latest_ids = validate_offline_baseline(latest_rows, isin)
                    if latest_ids != before_ids or _has_active_ayar_buy(latest_rows, isin):
                        return False
                    return True

                result = submit_ayar_offline_order_once(
                    page,
                    isin=isin,
                    symbol_name=symbol_name,
                    budget_toman=budget_toman,
                    buying_power_rial=initial_cash,
                    constraints=constraints,
                    before_rows=before_rows,
                    pre_submit_validate=pre_submit_validate,
                    reconcile=lambda: read_active_offline_order_rows(context.request, token),
                )
                submit_attempted = True
                # Do not log broker draft IDs, price, quantity, balance, credentials or tokens.
                return emit("BROKER_OFFLINE_ORDER_VERIFIED", submit_attempted=True)
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except OrderSubmissionUncertain:
        return emit("SUBMISSION_OUTCOME_UNCERTAIN_DO_NOT_RERUN_CHECK_MOFID", 9, submit_attempted=True)
    except Exception as exc:
        raw = str(exc)
        safe = raw if re.fullmatch(r"[A-Z0-9_]{1,120}", raw.upper()) else type(exc).__name__.upper()
        return emit(safe or "AYAR_OFFLINE_ORDER_FAILED", 10, submit_attempted=submit_attempted)


if __name__ == "__main__":
    sys.exit(main())
