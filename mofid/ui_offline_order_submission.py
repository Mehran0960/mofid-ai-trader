"""One-shot UI submission for Mofid's offline-order ticket.

The adapter selects the exact broker instrument, switches to the offline tab
before filling order fields, clicks once, then requires a uniquely matching new
draft ID in the broker's read-only offline-order list. It never uses the MTS
HTTP order-write API and never retries an uncertain click.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Sequence
from urllib.parse import urlparse

from .autonomous_policy import AutonomousReleaseContext, evaluate_autonomous_release
from .order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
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
from .ui_order_reconciliation import normalise_label


@dataclass(frozen=True)
class OfflineOrderSubmissionResult:
    status: str
    draft_id: str | None = None
    reason: str = ""


class OfflineOrderPreparationError(RuntimeError):
    """The visible offline ticket could not be prepared with certainty."""


def _side_code(value: object) -> int | None:
    try:
        code = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return code if code in {0, 1} else None


def _digits_only(value: object) -> str:
    table = str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
        "01234567890123456789",
    )
    return "".join(ch for ch in str(value or "").translate(table) if ch.isdigit())


def _prepare_offline_order_form(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    *,
    timeout_ms: int,
) -> str:
    """Prepare an exact offline ticket without touching the final submit control."""
    side = str(draft.side).upper()
    if side not in {"BUY", "SELL"}:
        raise OfflineOrderPreparationError("INVALID_ORDER_SIDE")
    if not draft.symbol_name.strip() or not draft.isin.strip():
        raise OfflineOrderPreparationError("MISSING_SYMBOL_IDENTITY")
    if draft.is_active is not True:
        raise OfflineOrderPreparationError("INACTIVE_BROKER_INSTRUMENT")
    if not decision.allowed or decision.quantity <= 0:
        raise OfflineOrderPreparationError("RISK_ENGINE_BLOCKED_ORDER")
    if not int(draft.min_quantity) <= int(decision.quantity) <= int(draft.max_quantity):
        raise OfflineOrderPreparationError("QUANTITY_OUTSIDE_BROKER_LIMITS")
    if not int(draft.low_allowed_price) <= int(draft.price) <= int(draft.high_allowed_price):
        raise OfflineOrderPreparationError("PRICE_OUTSIDE_BROKER_LIMITS")

    host = (urlparse(str(getattr(page, "url", ""))).hostname or "").lower()
    if host != "d.easytrader.ir":
        raise OfflineOrderPreparationError("UNEXPECTED_EASYTRADER_HOST")

    panel_selector = BUY_PANEL if side == "BUY" else SELL_PANEL
    submit_selector = BUY_SUBMIT if side == "BUY" else SELL_SUBMIT
    tabs_selector = f"button.order-form-{side.lower()}-tab"

    try:
        menu = page.locator(SEARCH_MENU)
        if menu.count() != 1 or not menu.first.is_visible():
            raise OfflineOrderPreparationError("SYMBOL_SEARCH_NOT_UNIQUE")
        menu.first.click(timeout=timeout_ms)

        search = page.locator(SEARCH_INPUT)
        search.wait_for(state="visible", timeout=timeout_ms)
        search.fill(draft.symbol_name.strip())

        items = page.locator(SEARCH_ITEMS)
        chosen = None
        expected = f"search-item-name-{draft.symbol_name.strip()}"
        for _ in range(32):
            for index in range(items.count()):
                item = items.nth(index)
                if (item.get_attribute("data-cy") or "") == expected and item.is_visible():
                    if chosen is not None:
                        raise OfflineOrderPreparationError("AMBIGUOUS_EXACT_SYMBOL")
                    chosen = item
            if chosen is not None:
                break
            page.wait_for_timeout(200)
        if chosen is None:
            raise OfflineOrderPreparationError("EXACT_SYMBOL_NOT_FOUND")
        chosen.click(timeout=timeout_ms)

        panel = page.locator(panel_selector)
        panel.wait_for(state="visible", timeout=timeout_ms)
        if panel.count() != 1:
            raise OfflineOrderPreparationError("ORDER_SIDE_PANEL_NOT_UNIQUE")
        panel.first.click(timeout=timeout_ms)

        header = page.locator(FORM_SYMBOL)
        header.wait_for(state="visible", timeout=timeout_ms)
        header_text = header.first.inner_text(timeout=timeout_ms).strip()
        if draft.symbol_name.strip() not in header_text:
            raise OfflineOrderPreparationError("ORDER_TICKET_SYMBOL_MISMATCH")

        # Switch to offline before entering price or quantity. The previous
        # implementation populated the ordinary ticket first, then changed mode.
        tabs = page.locator(tabs_selector)
        offline_tab = None
        for index in range(tabs.count()):
            candidate = tabs.nth(index)
            if candidate.is_visible() and (candidate.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                if offline_tab is not None:
                    raise OfflineOrderPreparationError("AMBIGUOUS_OFFLINE_TAB")
                offline_tab = candidate
        if offline_tab is None:
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_FOUND")
        if (offline_tab.get_attribute("type") or "") != "button":
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_A_BUTTON")

        active_class = str(offline_tab.get_attribute("class") or "")
        if "active" not in active_class.split():
            offline_tab.click(timeout=timeout_ms)
            page.wait_for_timeout(250)

        # Re-query after a possible React re-render; never trust a stale locator.
        tabs = page.locator(tabs_selector)
        confirmed = []
        for index in range(tabs.count()):
            candidate = tabs.nth(index)
            if candidate.is_visible() and (candidate.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                confirmed.append(candidate)
        if len(confirmed) != 1:
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_UNIQUE_AFTER_SWITCH")
        if "active" not in str(confirmed[0].get_attribute("class") or "").split():
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_CONFIRMED_ACTIVE")

        price = page.locator(PRICE_INPUT)
        quantity = page.locator(QUANTITY_INPUT)
        if price.count() != 1 or quantity.count() != 1:
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_UNIQUE")
        if not price.first.is_visible() or not quantity.first.is_visible():
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_VISIBLE")
        price.first.fill(str(int(draft.price)))
        quantity.first.fill(str(int(decision.quantity)))
        if _digits_only(price.first.input_value()) != str(int(draft.price)):
            raise OfflineOrderPreparationError("OFFLINE_PRICE_MISMATCH")
        if _digits_only(quantity.first.input_value()) != str(int(decision.quantity)):
            raise OfflineOrderPreparationError("OFFLINE_QUANTITY_MISMATCH")

        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            raise OfflineOrderPreparationError("OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE")
        return submit_selector
    except OfflineOrderPreparationError:
        raise
    except Exception as exc:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        raise OfflineOrderPreparationError("OFFLINE_FORM_PREPARATION_UNCERTAIN") from exc


def submit_offline_order_once(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    release: AutonomousReleaseContext,
    *,
    before_draft_ids: Sequence[str],
    reconcile: Callable[[object], dict],
    timeout_ms: int = 8_000,
) -> OfflineOrderSubmissionResult:
    """Submit one offline limit order and verify its unique new broker draft ID."""
    gate = evaluate_autonomous_release(release)
    if not gate.allowed:
        return OfflineOrderSubmissionResult("BLOCKED", reason=",".join(gate.reasons))
    if release.mode != "live" or release.channel != "offline":
        return OfflineOrderSubmissionResult("BLOCKED", reason="LIVE_OFFLINE_CHANNEL_REQUIRED")

    before = {str(value).strip() for value in before_draft_ids if str(value).strip()}
    if not before:
        return OfflineOrderSubmissionResult(
            "BLOCKED", reason="FRESH_OFFLINE_DRAFT_ID_SNAPSHOT_REQUIRED"
        )

    try:
        submit_selector = _prepare_offline_order_form(
            page, draft, decision, timeout_ms=timeout_ms
        )
    except OfflineOrderPreparationError as exc:
        return OfflineOrderSubmissionResult("BLOCKED", reason=str(exc))

    # Exactly one click. Any exception from this point is an uncertain broker
    # outcome; callers must reconcile manually and must never retry automatically.
    try:
        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE")
        submit.first.click(timeout=timeout_ms)
    except Exception as exc:
        raise OrderSubmissionUncertain("OFFLINE_UI_SUBMIT_OUTCOME_UNCERTAIN_NO_RETRY") from exc

    try:
        observed = reconcile(page)
    except Exception as exc:
        raise OrderSubmissionUncertain(
            "OFFLINE_ORDER_RECONCILIATION_FAILED_AFTER_CLICK_NO_RETRY"
        ) from exc
    if not isinstance(observed, dict) or observed.get("status") != "OFFLINE_ORDER_LIST_READY":
        raise OrderSubmissionUncertain("OFFLINE_ORDER_LIST_UNCERTAIN_AFTER_CLICK_NO_RETRY")

    expected_side_code = 0 if str(draft.side).upper() == "BUY" else 1
    matches = []
    for row in observed.get("rows", []):
        if not isinstance(row, Mapping):
            continue
        draft_id = str(row.get("draft_id") or "").strip()
        if (
            draft_id and draft_id not in before
            and normalise_label(row.get("symbol_isin")) == normalise_label(draft.isin)
            and _side_code(row.get("side")) == expected_side_code
            and row.get("volume") == int(decision.quantity)
            and row.get("price") == int(draft.price)
        ):
            matches.append(row)

    if len(matches) != 1:
        raise OrderSubmissionUncertain(
            "NEW_OFFLINE_BROKER_ORDER_NOT_UNIQUELY_VERIFIED_NO_RETRY"
        )
    return OfflineOrderSubmissionResult(
        "BROKER_OFFLINE_ORDER_VISIBLE",
        draft_id=str(matches[0]["draft_id"]),
        reason=str(matches[0].get("state") or matches[0].get("draft_state") or ""),
    )


def _parse_ui_positive_integer(value: object, *, error_code: str) -> int:
    """Parse an integer shown by the broker without guessing decimal notation."""
    translated = str(value or "").strip().translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
    ))
    cleaned = (
        translated.replace(",", "")
        .replace("٬", "")
        .replace(" ", "")
        .replace("\u00a0", "")
    )
    if not cleaned.isdigit():
        raise OfflineOrderPreparationError(error_code)
    parsed = int(cleaned)
    if parsed <= 0:
        raise OfflineOrderPreparationError(error_code)
    return parsed


def open_offline_order_form_with_prefilled_price(
    page,
    *,
    side: str,
    symbol_name: str,
    timeout_ms: int = 10_000,
) -> tuple[str, int]:
    """Open the exact offline ticket and read its broker-prefilled price.

    This function never fills or changes the price field and never clicks the
    final submit control. Callers must size the quantity from the returned
    price, then use fill_offline_quantity_without_price_change().
    """
    side = str(side).upper()
    if side not in {"BUY", "SELL"}:
        raise OfflineOrderPreparationError("INVALID_ORDER_SIDE")
    if not str(symbol_name or "").strip():
        raise OfflineOrderPreparationError("MISSING_SYMBOL_IDENTITY")

    host = (urlparse(str(getattr(page, "url", ""))).hostname or "").lower()
    if host != "d.easytrader.ir":
        raise OfflineOrderPreparationError("UNEXPECTED_EASYTRADER_HOST")

    panel_selector = BUY_PANEL if side == "BUY" else SELL_PANEL
    submit_selector = BUY_SUBMIT if side == "BUY" else SELL_SUBMIT
    tabs_selector = f"button.order-form-{side.lower()}-tab"

    try:
        menu = page.locator(SEARCH_MENU)
        if menu.count() != 1 or not menu.first.is_visible():
            raise OfflineOrderPreparationError("SYMBOL_SEARCH_NOT_UNIQUE")
        menu.first.click(timeout=timeout_ms)

        search = page.locator(SEARCH_INPUT)
        search.wait_for(state="visible", timeout=timeout_ms)
        search.fill(symbol_name.strip())

        items = page.locator(SEARCH_ITEMS)
        chosen = None
        expected = f"search-item-name-{symbol_name.strip()}"
        for _ in range(32):
            for index in range(items.count()):
                item = items.nth(index)
                if (item.get_attribute("data-cy") or "") == expected and item.is_visible():
                    if chosen is not None:
                        raise OfflineOrderPreparationError("AMBIGUOUS_EXACT_SYMBOL")
                    chosen = item
            if chosen is not None:
                break
            page.wait_for_timeout(200)
        if chosen is None:
            raise OfflineOrderPreparationError("EXACT_SYMBOL_NOT_FOUND")
        chosen.click(timeout=timeout_ms)

        panel = page.locator(panel_selector)
        panel.wait_for(state="visible", timeout=timeout_ms)
        if panel.count() != 1:
            raise OfflineOrderPreparationError("ORDER_SIDE_PANEL_NOT_UNIQUE")
        panel.first.click(timeout=timeout_ms)

        header = page.locator(FORM_SYMBOL)
        header.wait_for(state="visible", timeout=timeout_ms)
        header_text = header.first.inner_text(timeout=timeout_ms).strip()
        if symbol_name.strip() not in header_text:
            raise OfflineOrderPreparationError("ORDER_TICKET_SYMBOL_MISMATCH")

        tabs = page.locator(tabs_selector)
        offline_tabs = []
        for index in range(tabs.count()):
            candidate = tabs.nth(index)
            if candidate.is_visible() and (candidate.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                offline_tabs.append(candidate)
        if len(offline_tabs) != 1:
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_UNIQUE")
        offline_tab = offline_tabs[0]
        if (offline_tab.get_attribute("type") or "") != "button":
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_A_BUTTON")

        active_class = str(offline_tab.get_attribute("class") or "")
        if "active" not in active_class.split():
            offline_tab.click(timeout=timeout_ms)
            page.wait_for_timeout(250)

        # Re-query after React may have replaced the ticket controls.
        tabs = page.locator(tabs_selector)
        confirmed = []
        for index in range(tabs.count()):
            candidate = tabs.nth(index)
            if candidate.is_visible() and (candidate.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                confirmed.append(candidate)
        if len(confirmed) != 1:
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_UNIQUE_AFTER_SWITCH")
        if "active" not in str(confirmed[0].get_attribute("class") or "").split():
            raise OfflineOrderPreparationError("OFFLINE_TAB_NOT_CONFIRMED_ACTIVE")

        price = page.locator(PRICE_INPUT)
        quantity = page.locator(QUANTITY_INPUT)
        if price.count() != 1 or quantity.count() != 1:
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_UNIQUE")
        if not price.first.is_visible() or not quantity.first.is_visible():
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_VISIBLE")

        # Read the value Mofid populated. Do not query or overwrite a reference
        # price from a separate market-data endpoint.
        prefilled_price = _parse_ui_positive_integer(
            price.first.input_value(), error_code="BROKER_PREFILLED_PRICE_UNAVAILABLE"
        )
        return submit_selector, prefilled_price
    except OfflineOrderPreparationError:
        raise
    except Exception as exc:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        raise OfflineOrderPreparationError("OFFLINE_FORM_OPEN_OR_PRICE_READ_UNCERTAIN") from exc


def fill_offline_quantity_without_price_change(
    page,
    *,
    price_rial: int,
    quantity_value: int,
    low_allowed_price: int,
    high_allowed_price: int,
    min_quantity: int,
    max_quantity: int,
    price_tick_size: int | None = None,
    timeout_ms: int = 10_000,
) -> str:
    """Fill only quantity; enforce that Mofid's prefilled price stays unchanged."""
    if price_rial <= 0 or low_allowed_price <= 0 or high_allowed_price < low_allowed_price:
        raise OfflineOrderPreparationError("BROKER_PRICE_LIMITS_UNAVAILABLE")
    if not low_allowed_price <= price_rial <= high_allowed_price:
        raise OfflineOrderPreparationError("PREFILLED_PRICE_OUTSIDE_BROKER_LIMITS")
    if price_tick_size is not None and (
        price_tick_size <= 0 or price_rial % price_tick_size
    ):
        raise OfflineOrderPreparationError("PREFILLED_PRICE_NOT_ON_BROKER_TICK_SIZE")
    if min_quantity <= 0 or max_quantity < min_quantity:
        raise OfflineOrderPreparationError("BROKER_BUY_QUANTITY_LIMITS_UNAVAILABLE")
    if not min_quantity <= quantity_value <= max_quantity:
        raise OfflineOrderPreparationError("QUANTITY_OUTSIDE_BROKER_LIMITS")

    side = "BUY"
    submit_selector = BUY_SUBMIT
    try:
        price = page.locator(PRICE_INPUT)
        quantity = page.locator(QUANTITY_INPUT)
        if price.count() != 1 or quantity.count() != 1:
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_UNIQUE")
        if not price.first.is_visible() or not quantity.first.is_visible():
            raise OfflineOrderPreparationError("OFFLINE_FIELDS_NOT_VISIBLE")

        before_price = _parse_ui_positive_integer(
            price.first.input_value(), error_code="BROKER_PREFILLED_PRICE_UNAVAILABLE"
        )
        if before_price != int(price_rial):
            raise OfflineOrderPreparationError("BROKER_PREFILLED_PRICE_CHANGED")

        quantity.first.fill(str(int(quantity_value)))
        after_price = _parse_ui_positive_integer(
            price.first.input_value(), error_code="BROKER_PREFILLED_PRICE_UNAVAILABLE"
        )
        after_quantity = _parse_ui_positive_integer(
            quantity.first.input_value(), error_code="OFFLINE_QUANTITY_VALUE_INVALID"
        )
        if after_price != int(price_rial):
            raise OfflineOrderPreparationError("BROKER_PREFILLED_PRICE_CHANGED")
        if after_quantity != int(quantity_value):
            raise OfflineOrderPreparationError("OFFLINE_QUANTITY_MISMATCH")

        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            raise OfflineOrderPreparationError("OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE")
        return submit_selector
    except OfflineOrderPreparationError:
        raise
    except Exception as exc:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        raise OfflineOrderPreparationError("OFFLINE_QUANTITY_PREPARATION_UNCERTAIN") from exc
