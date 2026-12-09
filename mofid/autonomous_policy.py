"""Fail-closed release gate for unattended Mofid execution.

This module does not submit orders. It decides whether an already risk-approved
intent may be handed to a separately verified execution adapter.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class AutonomousReleaseContext:
    mode: str
    channel: str
    now: datetime
    intent_expires_at: datetime
    quote_age_seconds: float
    max_quote_age_seconds: float
    account_state_verified: bool
    route_authorized: bool
    algorithm_permission_confirmed: bool
    ui_adapter_verified: bool
    reconciliation_verified: bool
    kill_switch_active: bool
    idempotency_key: str
    already_submitted: bool = False
    offline_cancel_adapter_verified: bool = False
    preopen_revalidation_verified: bool = False


@dataclass(frozen=True)
class AutonomousReleaseDecision:
    allowed: bool
    reasons: tuple[str, ...]


def evaluate_autonomous_release(
    context: AutonomousReleaseContext,
) -> AutonomousReleaseDecision:
    """Return whether unattended execution may proceed; fail closed by default."""
    reasons: list[str] = []

    if context.mode not in {"paper", "live"}:
        reasons.append("INVALID_EXECUTION_MODE")
    if context.channel not in {"online", "offline"}:
        reasons.append("INVALID_ORDER_CHANNEL")
    if context.now.tzinfo is None or context.intent_expires_at.tzinfo is None:
        reasons.append("TIMEZONE_AWARE_TIMESTAMPS_REQUIRED")
    elif context.intent_expires_at <= context.now:
        reasons.append("ORDER_INTENT_EXPIRED")

    if not context.idempotency_key.strip():
        reasons.append("MISSING_IDEMPOTENCY_KEY")
    if context.already_submitted:
        reasons.append("DUPLICATE_INTENT_ALREADY_SUBMITTED")
    if context.kill_switch_active:
        reasons.append("KILL_SWITCH_ACTIVE")
    if context.quote_age_seconds < 0 or context.max_quote_age_seconds <= 0:
        reasons.append("INVALID_QUOTE_AGE")
    elif context.quote_age_seconds > context.max_quote_age_seconds:
        reasons.append("STALE_MARKET_DATA")

    if context.mode == "live":
        if not context.account_state_verified:
            reasons.append("ACCOUNT_STATE_NOT_VERIFIED")
        if not context.route_authorized:
            reasons.append("BROKER_ROUTE_NOT_AUTHORIZED")
        if not context.algorithm_permission_confirmed:
            reasons.append("ALGORITHMIC_PERMISSION_NOT_CONFIRMED")
        if not context.ui_adapter_verified:
            reasons.append("VISIBLE_UI_ADAPTER_NOT_VERIFIED")
        if not context.reconciliation_verified:
            reasons.append("ORDER_RECONCILIATION_NOT_VERIFIED")
        if context.channel == "offline":
            if not context.offline_cancel_adapter_verified:
                reasons.append("OFFLINE_CANCEL_ADAPTER_NOT_VERIFIED")
            if not context.preopen_revalidation_verified:
                reasons.append("PREOPEN_REVALIDATION_NOT_VERIFIED")

    # Paper mode is allowed for research only; it can never authorize a broker write.
    return AutonomousReleaseDecision(not reasons, tuple(reasons))
