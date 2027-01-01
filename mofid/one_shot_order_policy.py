"""Policy checks for one-shot Mofid orders and native Smart Orders.

This module is side-effect-free. It never authenticates, opens a broker ticket,
or submits an order. Smart Order limits and exclusions mirror the current
Mofid Learning article; the live UI adapter remains separately capability-gated.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
SMART_MIN_NOTIONAL_RIAL = 500_000_000   # 50 million toman
SMART_MAX_NOTIONAL_RIAL = 200_000_000_000  # 20 billion toman


@dataclass(frozen=True)
class OneShotDecision:
    allowed: bool
    reason_code: str


def validate_one_shot_identity(
    *,
    symbol: str,
    isin: str,
    side: str,
    channel: str,
    quantity: int,
    price_rial: int,
) -> OneShotDecision:
    """Validate a concrete broker identity and a positive one-order quantity."""
    if not isinstance(symbol, str) or not symbol.strip():
        return OneShotDecision(False, "SYMBOL_REQUIRED")
    if not isinstance(isin, str) or not ISIN_RE.fullmatch(isin.strip().upper()):
        return OneShotDecision(False, "BROKER_ISIN_INVALID")
    if str(side or "").strip().upper() != "BUY":
        return OneShotDecision(False, "ONE_SHOT_BUY_ONLY_IN_THIS_RELEASE")
    if str(channel or "").strip().lower() not in {"online", "offline"}:
        return OneShotDecision(False, "CHANNEL_ADAPTER_NOT_RELEASED")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
        return OneShotDecision(False, "QUANTITY_INVALID")
    if not isinstance(price_rial, int) or isinstance(price_rial, bool) or price_rial <= 0:
        return OneShotDecision(False, "BROKER_PREFILLED_PRICE_REQUIRED")
    return OneShotDecision(True, "ONE_SHOT_ORDER_INPUTS_VALID")


def evaluate_smart_order_eligibility(
    *,
    side: str,
    order_value_rial: int,
    market_state: str,
    market_class: str,
    ipo_age_days: int | None,
    queue_state: str | None,
    agreement_confirmed: bool = False,
    same_side_order_exists: bool = False,
) -> OneShotDecision:
    """Apply published Mofid native Smart Order exclusions and value bounds.

    The broker's Smart Order is not the same thing as a standard limit order:
    the request is handed to Mofid's execution algorithm and may remain
    partially or wholly unexecuted.
    """
    if str(side or "").strip().upper() not in {"BUY", "SELL"}:
        return OneShotDecision(False, "SMART_SIDE_INVALID")
    if agreement_confirmed is not True:
        return OneShotDecision(False, "SMART_ORDER_AGREEMENT_NOT_CONFIRMED")
    if same_side_order_exists is not False:
        return OneShotDecision(False, "SMART_ORDER_ALREADY_EXISTS_FOR_SYMBOL_AND_SIDE")
    if str(market_class or "").strip().lower() == "option":
        return OneShotDecision(False, "SMART_ORDERS_UNAVAILABLE_FOR_OPTIONS")
    if str(market_class or "").strip().lower() not in {
        "equity", "gold_silver", "fixed_income", "extended_fund"
    }:
        return OneShotDecision(False, "SMART_ORDER_ASSET_CLASS_NOT_VERIFIED")
    if not isinstance(order_value_rial, int) or isinstance(order_value_rial, bool):
        return OneShotDecision(False, "SMART_ORDER_VALUE_UNVERIFIED")
    if not SMART_MIN_NOTIONAL_RIAL <= order_value_rial <= SMART_MAX_NOTIONAL_RIAL:
        return OneShotDecision(False, "SMART_ORDER_VALUE_OUTSIDE_MOFID_LIMITS")
    if str(market_state or "").strip().upper() != "OPEN":
        return OneShotDecision(False, "SMART_ORDERS_NOT_ALLOWED_OUTSIDE_CONTINUOUS_SESSION")
    if ipo_age_days is None:
        return OneShotDecision(False, "IPO_AGE_NOT_VERIFIED")
    if isinstance(ipo_age_days, bool) or not isinstance(ipo_age_days, int) or ipo_age_days < 0:
        return OneShotDecision(False, "IPO_AGE_INVALID")
    if ipo_age_days < 10:
        return OneShotDecision(False, "SMART_ORDERS_BLOCKED_FOR_RECENT_IPO")
    queue = str(queue_state or "").strip().upper()
    if queue in {"BUY_QUEUE", "SELL_QUEUE", "BUY_QUEUE_LOCKED", "SELL_QUEUE_LOCKED"}:
        return OneShotDecision(False, "SMART_ORDERS_BLOCKED_IN_PRICE_QUEUE")
    if queue not in {"NONE", "NORMAL", "NO_QUEUE"}:
        return OneShotDecision(False, "SMART_QUEUE_STATE_UNVERIFIED")
    return OneShotDecision(True, "SMART_ORDER_POLICY_ELIGIBLE")
