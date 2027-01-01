"""UI-first EasyTrader order-form preparation.

This module uses visible browser controls only. It can select a symbol and
populate a draft order, but deliberately NEVER clicks the final submit button.
Submission stays locked until a separate, tested order-list reconciliation and
release process exists.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from .order_execution import OrderDecision, OrderDraft
from .order_form_probe import (
    BUY_PANEL,
    BUY_SUBMIT,
    FORM_SYMBOL,
    PRICE_INPUT,
    QUANTITY_INPUT,
    SEARCH_INPUT,
    SEARCH_ITEMS,
    SEARCH_MENU,
    SELL_PANEL,
    SELL_SUBMIT,
)


ALLOWED_HOSTS = frozenset({"d.easytrader.ir"})


class UiOrderPreparationError(RuntimeError):
    """The visible order form could not be prepared with certainty."""


@dataclass(frozen=True)
class UiOrderDraftResult:
    status: str
    symbol_name: str
    isin: str
    side: str
    price: int
    quantity: int
    submit_button_ready: bool
    submitted: bool = False


def _digits_only(value: object) -> str:
    text = str(value or "")
    table = str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789",
    )
    text = text.translate(table)
    return "".join(char for char in text if char.isdigit())


def _visible_enabled(page, selector: str) -> bool:
    locator = page.locator(selector)
    return (
        locator.count() > 0
        and locator.first.is_visible()
        and locator.first.is_enabled()
    )


def prepare_ui_order(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    *,
    timeout_ms: int = 8_000,
    preserve_prefilled_price: bool = False,
) -> UiOrderDraftResult:
    """Populate and verify a single order draft without submitting it.

    The decision must already have passed the deterministic risk engine.
    The method fails closed on unknown pages, ambiguous symbol selection,
    mismatched ticket headers, field-value mismatch, or disabled submit control.
    """
    if not decision.allowed or decision.quantity <= 0:
        raise UiOrderPreparationError("RISK_ENGINE_BLOCKED_ORDER")
    side = str(draft.side).upper()
    if side not in {"BUY", "SELL"}:
        raise UiOrderPreparationError("INVALID_ORDER_SIDE")
    if not draft.symbol_name.strip() or not draft.isin.strip():
        raise UiOrderPreparationError("MISSING_SYMBOL_IDENTITY")
    if draft.price <= 0 or decision.quantity <= 0:
        raise UiOrderPreparationError("INVALID_PRICE_OR_QUANTITY")

    host = (urlparse(str(getattr(page, "url", ""))).hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise UiOrderPreparationError("UNEXPECTED_EASYTRADER_HOST")

    submit_selector = BUY_SUBMIT if side == "BUY" else SELL_SUBMIT
    panel_selector = BUY_PANEL if side == "BUY" else SELL_PANEL

    try:
        search_menu = page.locator(SEARCH_MENU)
        if search_menu.count() == 0 or not search_menu.first.is_visible():
            raise UiOrderPreparationError("SYMBOL_SEARCH_NOT_VISIBLE")
        search_menu.first.click(timeout=timeout_ms)

        search = page.locator(SEARCH_INPUT)
        search.wait_for(state="visible", timeout=timeout_ms)
        search.fill(draft.symbol_name.strip())

        items = page.locator(SEARCH_ITEMS)
        chosen = None
        expected_data_cy = f"search-item-name-{draft.symbol_name.strip()}"
        for _ in range(32):
            for index in range(items.count()):
                item = items.nth(index)
                if (item.get_attribute("data-cy") or "") == expected_data_cy:
                    chosen = item
                    break
            if chosen is not None:
                break
            page.wait_for_timeout(200)
        if chosen is None:
            raise UiOrderPreparationError("EXACT_SYMBOL_NOT_FOUND")
        chosen.click(timeout=timeout_ms)

        panel = page.locator(panel_selector)
        panel.wait_for(state="visible", timeout=timeout_ms)
        panel.first.click(timeout=timeout_ms)

        header = page.locator(FORM_SYMBOL)
        header.wait_for(state="visible", timeout=timeout_ms)
        header_text = header.first.inner_text(timeout=timeout_ms).strip()
        if draft.symbol_name.strip() not in header_text:
            raise UiOrderPreparationError("ORDER_TICKET_SYMBOL_MISMATCH")

        price = page.locator(PRICE_INPUT)
        quantity = page.locator(QUANTITY_INPUT)
        price.wait_for(state="visible", timeout=timeout_ms)
        quantity.wait_for(state="visible", timeout=timeout_ms)
        if preserve_prefilled_price:
            tabs = page.locator(f"button.order-form-{side.lower()}-tab")
            matches = []
            for index in range(tabs.count()):
                item = tabs.nth(index)
                if item.is_visible() and (item.inner_text(timeout=1_000) or "").strip() == "عادی":
                    matches.append(item)
            if len(matches) != 1:
                raise UiOrderPreparationError("ONLINE_MODE_TAB_NOT_UNIQUE")
            active_class = str(matches[0].get_attribute("class") or "")
            if "active" not in active_class.split():
                matches[0].click(timeout=timeout_ms)
                page.wait_for_timeout(250)
            tabs = page.locator(f"button.order-form-{side.lower()}-tab")
            confirmed = []
            for index in range(tabs.count()):
                item = tabs.nth(index)
                if item.is_visible() and (item.inner_text(timeout=1_000) or "").strip() == "عادی":
                    confirmed.append(item)
            if (
                len(confirmed) != 1
                or "active" not in str(confirmed[0].get_attribute("class") or "").split()
            ):
                raise UiOrderPreparationError("ONLINE_MODE_TAB_NOT_ACTIVE")
        else:
            price.fill(str(int(draft.price)))
        quantity.fill(str(int(decision.quantity)))

        if _digits_only(price.input_value()) != str(int(draft.price)):
            raise UiOrderPreparationError("PRICE_FIELD_VALUE_MISMATCH")
        if _digits_only(quantity.input_value()) != str(int(decision.quantity)):
            raise UiOrderPreparationError("QUANTITY_FIELD_VALUE_MISMATCH")
        if not _visible_enabled(page, submit_selector):
            raise UiOrderPreparationError("SUBMIT_CONTROL_NOT_READY")

        # Intentionally do not click submit. A separate release must implement
        # broker-visible reconciliation before any live order can be sent.
        return UiOrderDraftResult(
            status="FORM_POPULATED_NOT_SUBMITTED",
            symbol_name=draft.symbol_name,
            isin=draft.isin,
            side=side,
            price=int(draft.price),
            quantity=int(decision.quantity),
            submit_button_ready=True,
            submitted=False,
        )
    except UiOrderPreparationError:
        raise
    except Exception as exc:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        raise UiOrderPreparationError("UI_PREPARATION_UNCERTAIN") from exc
