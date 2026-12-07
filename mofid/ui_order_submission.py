"""One-shot, fail-closed submission through the visible EasyTrader ticket.

No HTTP order endpoint is used. A click is never retried. The caller must
supply a pre-submit order-ID snapshot and a broker-visible reconciliation
callback; an ambiguous outcome is returned as uncertain and blocks retries.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from .autonomous_policy import AutonomousReleaseContext, evaluate_autonomous_release
from .order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from .order_form_probe import BUY_SUBMIT, SELL_SUBMIT
from .ui_order_execution import prepare_ui_order
from .ui_order_reconciliation import normalise_label


@dataclass(frozen=True)
class UiOrderSubmissionResult:
    status: str
    broker_order_id: str | None = None
    reason: str = ""


def submit_ui_order_once(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    release: AutonomousReleaseContext,
    *,
    before_order_ids: Sequence[str],
    catalogue: Sequence[Mapping[str, object]],
    reconcile: Callable[[object, Sequence[Mapping[str, object]]], dict],
    timeout_ms: int = 8_000,
) -> UiOrderSubmissionResult:
    """Submit one online limit order once and verify it in the broker order book."""
    gate = evaluate_autonomous_release(release)
    if not gate.allowed:
        return UiOrderSubmissionResult("BLOCKED", reason=",".join(gate.reasons))
    if release.mode != "live" or release.channel != "online":
        return UiOrderSubmissionResult("BLOCKED", reason="LIVE_ONLINE_CHANNEL_REQUIRED")
    if not decision.allowed or decision.quantity <= 0:
        return UiOrderSubmissionResult("BLOCKED", reason="RISK_ENGINE_BLOCKED_ORDER")

    before = {normalise_label(value) for value in before_order_ids if str(value).strip()}
    if not before:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="FRESH_PRE_SUBMIT_ORDER_ID_SNAPSHOT_REQUIRED"
        )

    try:
        prepared = prepare_ui_order(page, draft, decision, timeout_ms=timeout_ms)
    except Exception as exc:
        return UiOrderSubmissionResult(
            "BLOCKED", reason="FORM_PREPARATION_" + type(exc).__name__
        )
    if prepared.submitted or not prepared.submit_button_ready:
        return UiOrderSubmissionResult("BLOCKED", reason="FORM_NOT_READY_FOR_ONE_SHOT")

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
            order_id and order_id not in before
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
