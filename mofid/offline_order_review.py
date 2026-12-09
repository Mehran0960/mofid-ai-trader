"""Fail-closed review policy for pending offline orders before market open.

This module only decides whether a pending order should be kept, cancelled,
or reconciled. It does not click UI controls or call a broker mutation endpoint.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite


@dataclass(frozen=True)
class OfflineOrderReview:
    action: str
    reason: str


_TERMINAL = frozenset({
    "CANCELLED", "CANCELED", "REJECTED", "FILLED", "EXECUTED",
    "EXPIRED", "DELETED", "DONE",
})
_ACTIVE = frozenset({"ACTIVE", "PENDING", "OPEN", "WAITING", "REGISTERED"})
_PARTIAL = frozenset({"PARTIAL", "PARTIALLY_FILLED", "PARTIAL_FILLED"})


def review_pending_offline_order(
    *,
    order_state: object,
    now: datetime,
    market_open_at: datetime,
    intent_expires_at: datetime,
    quote_at: datetime | None,
    quote_price: float | None,
    entry_min: float | None,
    entry_max: float | None,
    expected_net_edge_pct: float | None,
    thesis_valid: bool | None,
    max_quote_age_seconds: int = 120,
) -> OfflineOrderReview:
    """Return KEEP_PENDING, CANCEL_BEFORE_OPEN, NO_ACTION, or RECONCILE_REQUIRED."""
    state = str(order_state or "").strip().upper()
    if state in _TERMINAL:
        return OfflineOrderReview("NO_ACTION", "ORDER_ALREADY_TERMINAL")
    if state in _PARTIAL:
        return OfflineOrderReview("RECONCILE_REQUIRED", "PARTIAL_FILL_MUST_BE_RECONCILED")
    if state not in _ACTIVE:
        return OfflineOrderReview("RECONCILE_REQUIRED", "ORDER_STATE_UNKNOWN")

    timestamps = (now, market_open_at, intent_expires_at, quote_at)
    if any(value is None or value.tzinfo is None or value.utcoffset() is None for value in timestamps):
        return OfflineOrderReview("RECONCILE_REQUIRED", "TIMEZONE_AWARE_TIMESTAMPS_REQUIRED")
    if max_quote_age_seconds < 1:
        return OfflineOrderReview("RECONCILE_REQUIRED", "INVALID_QUOTE_AGE_LIMIT")
    if now >= market_open_at:
        return OfflineOrderReview("RECONCILE_REQUIRED", "MARKET_OPENED_RECONCILE_BEFORE_ACTION")
    if intent_expires_at <= now:
        return OfflineOrderReview("CANCEL_BEFORE_OPEN", "ORDER_INTENT_EXPIRED")
    if thesis_valid is False:
        return OfflineOrderReview("CANCEL_BEFORE_OPEN", "TRADE_THESIS_INVALIDATED")
    if thesis_valid is not True:
        return OfflineOrderReview("RECONCILE_REQUIRED", "TRADE_THESIS_NOT_REVALIDATED")

    edge = _to_finite(expected_net_edge_pct)
    minimum = _to_finite(entry_min)
    maximum = _to_finite(entry_max)
    price = _to_finite(quote_price)
    if edge is None or minimum is None or maximum is None or price is None:
        return OfflineOrderReview("RECONCILE_REQUIRED", "PREOPEN_MARKET_EVIDENCE_INCOMPLETE")
    if edge <= 0:
        return OfflineOrderReview("CANCEL_BEFORE_OPEN", "NET_EDGE_NO_LONGER_POSITIVE")
    if minimum <= 0 or maximum < minimum:
        return OfflineOrderReview("RECONCILE_REQUIRED", "ENTRY_BAND_INVALID")
    age = (now - quote_at).total_seconds()
    if age < 0:
        return OfflineOrderReview("RECONCILE_REQUIRED", "QUOTE_TIMESTAMP_IN_FUTURE")
    if age > max_quote_age_seconds:
        return OfflineOrderReview("CANCEL_BEFORE_OPEN", "PREOPEN_QUOTE_STALE")
    if not minimum <= price <= maximum:
        return OfflineOrderReview("CANCEL_BEFORE_OPEN", "PRICE_LEFT_VALID_ENTRY_BAND")
    return OfflineOrderReview("KEEP_PENDING", "THESIS_EDGE_AND_FRESH_PRICE_STILL_VALID")


def _to_finite(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None
