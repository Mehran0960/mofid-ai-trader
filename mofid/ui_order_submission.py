"""Retired online submit entrypoint. All calls are hard-blocked.

New order intents are evaluated by mofid.unified_order_engine. No environment
variable or previous release object can re-enable this legacy function.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping, Sequence

from .autonomous_policy import AutonomousReleaseContext
from .order_execution import OrderDecision, OrderDraft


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
    read_open_orders: Callable[[], Sequence[Mapping[str, object]]],
    read_offline_orders: Callable[[], Sequence[Mapping[str, object]]] | None = None,
    pre_submit_revalidate: Callable[[OrderDraft, OrderDecision], bool] | None = None,
    catalogue: Sequence[Mapping[str, object]],
    reconcile: Callable[[object, Sequence[Mapping[str, object]]], dict],
    timeout_ms: int = 8_000,
    now: datetime | None = None,
) -> UiOrderSubmissionResult:
    """Return a blocked result without interacting with browser or broker."""
    return UiOrderSubmissionResult(
        "BLOCKED",
        reason="LEGACY_ONLINE_SUBMIT_DISABLED_USE_UNIFIED_ORDER_ENGINE",
    )
