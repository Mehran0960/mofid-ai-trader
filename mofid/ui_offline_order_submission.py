"""One-shot UI submission for Mofid's dedicated offline-order ticket.

The adapter uses the visible offline tab and its visible submit control. It
never calls the private order API directly, never retries a click, and requires
a new matching draft ID in the broker's read-only offline-order list.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from .autonomous_policy import AutonomousReleaseContext, evaluate_autonomous_release
from .order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from .order_form_probe import PRICE_INPUT, QUANTITY_INPUT, BUY_SUBMIT, SELL_SUBMIT
from .ui_order_execution import prepare_ui_order
from .ui_order_reconciliation import normalise_label


@dataclass(frozen=True)
class OfflineOrderSubmissionResult:
    status: str
    draft_id: str | None = None
    reason: str = ""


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
    if not decision.allowed or decision.quantity <= 0:
        return OfflineOrderSubmissionResult("BLOCKED", reason="RISK_ENGINE_BLOCKED_ORDER")

    before = {str(value).strip() for value in before_draft_ids if str(value).strip()}
    if not before:
        return OfflineOrderSubmissionResult(
            "BLOCKED", reason="FRESH_OFFLINE_DRAFT_ID_SNAPSHOT_REQUIRED"
        )

    try:
        prepared = prepare_ui_order(page, draft, decision, timeout_ms=timeout_ms)
    except Exception as exc:
        return OfflineOrderSubmissionResult(
            "BLOCKED", reason="FORM_PREPARATION_" + type(exc).__name__
        )
    if prepared.submitted or not prepared.submit_button_ready:
        return OfflineOrderSubmissionResult("BLOCKED", reason="FORM_NOT_READY_FOR_ONE_SHOT")

    side = str(draft.side).upper()
    if side not in {"BUY", "SELL"}:
        return OfflineOrderSubmissionResult("BLOCKED", reason="INVALID_ORDER_SIDE")
    tab_selector = f"button.order-form-{side.lower()}-tab"
    try:
        tabs = page.locator(tab_selector)
        offline_tab = None
        for index in range(tabs.count()):
            candidate = tabs.nth(index)
            if candidate.is_visible() and (candidate.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                offline_tab = candidate
                break
        if offline_tab is None:
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_TAB_NOT_FOUND")
        if (offline_tab.get_attribute("type") or "") != "button":
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_TAB_NOT_A_BUTTON")
        offline_tab.click(timeout=timeout_ms)
        page.wait_for_timeout(250)
        active_class = str(offline_tab.get_attribute("class") or "")
        if "active" not in active_class.split():
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_TAB_NOT_CONFIRMED_ACTIVE")

        price = page.locator(PRICE_INPUT)
        quantity = page.locator(QUANTITY_INPUT)
        if price.count() != 1 or quantity.count() != 1:
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_FIELDS_NOT_UNIQUE")
        price.fill(str(int(draft.price)))
        quantity.fill(str(int(decision.quantity)))
        if _digits_only(price.input_value()) != str(int(draft.price)):
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_PRICE_MISMATCH")
        if _digits_only(quantity.input_value()) != str(int(decision.quantity)):
            return OfflineOrderSubmissionResult("BLOCKED", reason="OFFLINE_QUANTITY_MISMATCH")

        submit_selector = BUY_SUBMIT if side == "BUY" else SELL_SUBMIT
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

    expected_side_code = 0 if side == "BUY" else 1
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
