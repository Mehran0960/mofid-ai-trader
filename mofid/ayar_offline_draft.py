"""Prepare and verify an AYAR offline BUY ticket without submitting it.

This is a non-transactional rehearsal: it logs in, checks the account's
offline-order entitlement, resolves AYAR from the live broker catalogue,
sizes within a hard budget, and fills the offline ticket. It NEVER clicks the
final submit control and therefore never creates an order.
"""
from __future__ import annotations

import math
import os
import re
import sys
from typing import Any, Mapping

from playwright.sync_api import sync_playwright

from .manual_offline_order import (
    _login_and_capture_token,
    _read_ayar_quote,
    _read_money,
    _read_symbol_catalogue,
    available_buying_power_rial,
)
from .offline_order_probe import read_active_offline_order_rows
from .order_execution import OrderDecision, OrderDraft
from .ui_offline_order_submission import _prepare_offline_order_form

MAX_BUDGET_TOMAN = 200_000
APP_HOST = "d.easytrader.ir"


def size_ayar_draft(
    *,
    budget_toman: int,
    price_rial: int,
    buying_power_rial: int,
    low_allowed_price: int,
    high_allowed_price: int,
    min_quantity: int,
    max_quantity: int,
    price_tick_size: int | None,
) -> tuple[int, int, int]:
    """Return quantity, notional and buffered cash requirement."""
    if budget_toman <= 0 or budget_toman > MAX_BUDGET_TOMAN:
        raise ValueError("BUDGET_OVER_CAP_OR_INVALID")
    if price_rial <= 0 or low_allowed_price <= 0 or high_allowed_price < low_allowed_price:
        raise ValueError("BROKER_PRICE_LIMITS_UNAVAILABLE")
    if not low_allowed_price <= price_rial <= high_allowed_price:
        raise ValueError("PRICE_OUTSIDE_CURRENT_BROKER_LIMITS")
    if min_quantity <= 0 or max_quantity < min_quantity:
        raise ValueError("BROKER_BUY_QUANTITY_LIMITS_UNAVAILABLE")
    if price_tick_size is not None and (
        price_tick_size <= 0 or price_rial % price_tick_size
    ):
        raise ValueError("PRICE_NOT_ON_BROKER_TICK_SIZE")

    budget_rial = int(budget_toman) * 10
    quantity = min(
        max_quantity,
        int(math.floor(budget_rial / (price_rial * 1.01))),
    )
    while quantity > 0 and math.ceil(quantity * price_rial * 1.01) > budget_rial:
        quantity -= 1
    if quantity < min_quantity:
        raise ValueError("BUDGET_BELOW_BROKER_MINIMUM_ORDER")
    notional = quantity * price_rial
    required = math.ceil(notional * 1.01)
    if required > budget_rial:
        raise ValueError("ORDER_BUDGET_CAP_EXCEEDED")
    if buying_power_rial < required:
        raise ValueError("INSUFFICIENT_AVAILABLE_BUYING_POWER")
    return quantity, notional, required


def _is_buy_side(value: object) -> bool:
    try:
        return int(str(value).strip()) == 0
    except (TypeError, ValueError):
        return str(value or "").strip().casefold() in {"buy", "خرید"}


def emit(code: str, exit_code: int = 0) -> int:
    print("RESULT=" + code)
    print("FINAL_SUBMIT_CLICKED=false")
    print("BROKER_ORDER_CREATED=false")
    print("PRIVATE_VALUES_LOGGED=false")
    return exit_code


def main() -> int:
    if os.environ.get("MOFID_PREPARE_AYAR_DRAFT", "").strip().lower() != "true":
        return emit("DRAFT_CONFIRMATION_NOT_SELECTED", 2)
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() != "true":
        return emit("GITHUB_ACTIONS_RUNTIME_REQUIRED", 3)
    if os.environ.get("GITHUB_ACTOR", "").strip() != "Mehran0960":
        return emit("UNTRUSTED_GITHUB_ACTOR_BLOCKED", 4)
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() != "1":
        return emit("RERUN_BLOCKED", 5)
    if os.environ.get("GITHUB_REF", "") != "refs/heads/main":
        return emit("UNTRUSTED_BRANCH_BLOCKED", 6)

    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit("MOFID_READONLY_SECRETS_MISSING", 5)
    try:
        budget_toman = int(os.environ.get("MOFID_AYAR_DRAFT_BUDGET_TOMAN", str(MAX_BUDGET_TOMAN)))
        if not 0 < budget_toman <= MAX_BUDGET_TOMAN:
            return emit("BUDGET_OVER_CAP_OR_INVALID", 6)
    except (TypeError, ValueError):
        return emit("BUDGET_OVER_CAP_OR_INVALID", 6)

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
                quote = _read_ayar_quote(context, token, isin)
                price_rial = int(quote["preferred_price_rial"])
                buying_power = available_buying_power_rial(_read_money(context, token))
                tick = int(quote["price_tick_size"] or 0) or None
                quantity, notional, _required = size_ayar_draft(
                    budget_toman=budget_toman,
                    price_rial=price_rial,
                    buying_power_rial=buying_power,
                    low_allowed_price=int(quote["low_allowed_price"]),
                    high_allowed_price=int(quote["high_allowed_price"]),
                    min_quantity=int(quote["min_valid_buy_volume"]),
                    max_quantity=int(quote["max_valid_buy_volume"]),
                    price_tick_size=tick,
                )

                active_rows = read_active_offline_order_rows(context.request, token)
                if not isinstance(active_rows, list):
                    return emit("OFFLINE_ORDER_BASELINE_INVALID", 7)
                for row in active_rows:
                    if not isinstance(row, Mapping):
                        return emit("OFFLINE_ORDER_BASELINE_ROW_INVALID", 7)
                    if (
                        str(row.get("symbol_isin") or "").strip().upper() == isin
                        and _is_buy_side(row.get("side"))
                    ):
                        return emit("ACTIVE_AYAR_BUY_ORDER_ALREADY_EXISTS", 8)

                draft = OrderDraft(
                    side="BUY",
                    isin=isin,
                    symbol_name=str(symbol["broker_symbol_name"]),
                    asset_class="gold_fund",
                    price=price_rial,
                    stop_price=None,
                    commission_rate=None,
                    low_allowed_price=int(quote["low_allowed_price"]),
                    high_allowed_price=int(quote["high_allowed_price"]),
                    min_quantity=int(quote["min_valid_buy_volume"]),
                    max_quantity=int(quote["max_valid_buy_volume"]),
                    requested_quantity=quantity,
                    is_active=True,
                )
                decision = OrderDecision(
                    allowed=True,
                    reason="USER_CONFIRMED_NON_TRANSACTIONAL_DRAFT_REHEARSAL",
                    quantity=quantity,
                    notional_rial=notional,
                )
                submit_selector = _prepare_offline_order_form(
                    page, draft, decision, timeout_ms=10_000
                )
                submit = page.locator(submit_selector)
                if (
                    submit.count() != 1
                    or not submit.first.is_visible()
                    or not submit.first.is_enabled()
                ):
                    return emit("OFFLINE_DRAFT_FORM_NOT_READY", 9)

                # Deliberately do not click submit. Closing the browser discards
                # this in-memory form; the broker receives no order request.
                return emit("OFFLINE_ORDER_FORM_READY_NOT_SUBMITTED")
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        raw = str(exc)
        safe = raw if re.fullmatch(r"[A-Z0-9_]{1,100}", raw.upper()) else type(exc).__name__.upper()
        return emit(safe or "AYAR_DRAFT_PREPARATION_FAILED", 10)


if __name__ == "__main__":
    sys.exit(main())
