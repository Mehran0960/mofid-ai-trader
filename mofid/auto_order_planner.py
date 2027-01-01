"""Deterministic order planning for the Mofid automatic-order system.

The planner consumes a validated filter profile, a market candidate and a
fresh broker snapshot. It never opens a browser or sends an order.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import floor, isfinite
import hashlib
import json
from typing import Any, Mapping, Sequence

from .auto_order_profile import AutoOrderProfile, evaluate_candidate


OPEN_STATES = frozenset({
    "PREPARED_NOT_SUBMITTED", "SUBMITTING", "ACKNOWLEDGED", "UNKNOWN",
    "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING",
})


@dataclass(frozen=True)
class PlannedOrder:
    status: str
    reason_codes: tuple[str, ...]
    intent_id: str | None = None
    idempotency_key: str | None = None
    profile_id: str | None = None
    profile_version: int | None = None
    symbol: str | None = None
    isin: str | None = None
    side: str | None = None
    channel: str | None = None
    price_policy: str | None = None
    price_rial: int | None = None
    quantity: int | None = None
    estimated_notional_toman: int | None = None
    expires_at: str | None = None
    max_order_value_toman: int | None = None
    max_orders_per_day: int | None = None
    max_open_orders: int | None = None
    max_open_orders_per_symbol: int | None = None
    cash_reserve_pct: float | None = None
    fee_buffer_pct: float | None = None


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _aware_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result.astimezone(timezone.utc)


def _fail(*reasons: str) -> PlannedOrder:
    return PlannedOrder(status="BLOCKED", reason_codes=tuple(dict.fromkeys(reasons)))


def _select_channel(profile: AutoOrderProfile, broker: Mapping[str, Any]) -> str | None:
    supported = broker.get("supported_channels")
    if not isinstance(supported, (list, tuple, set)):
        return None
    supported_set = {str(item).strip().lower() for item in supported}
    market_state = str(broker.get("market_state") or "").strip().upper()
    if profile.channel_policy == "online":
        return "online" if market_state == "OPEN" and "online" in supported_set else None
    if profile.channel_policy == "offline":
        return "offline" if "offline" in supported_set else None
    if market_state == "OPEN" and "online" in supported_set:
        return "online"
    if "offline" in supported_set:
        return "offline"
    return None


def _active_orders_for_symbol(
    rows: object, isin: str
) -> tuple[list[Mapping[str, Any]], bool]:
    if not isinstance(rows, (list, tuple)):
        return [], False
    active: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            return [], False
        state = str(row.get("state") or row.get("status") or "").strip().upper()
        if not state:
            return [], False
        if state not in OPEN_STATES and state not in {
            "FILLED", "REJECTED", "CANCELLED", "EXPIRED", "BLOCKED", "FAILED_SAFE"
        }:
            return [], False
        if state in OPEN_STATES:
            row_isin = str(row.get("isin") or "").strip().upper()
            if not row_isin:
                return [], False
            active.append(row)
    return [row for row in active if str(row.get("isin") or "").strip().upper() == isin], True


def plan_candidate_order(
    profile: AutoOrderProfile,
    candidate: Mapping[str, Any],
    broker: Mapping[str, Any],
    *,
    side: str,
    now: datetime | None = None,
    intent_ttl_seconds: int = 60,
) -> PlannedOrder:
    """Create one immutable order plan or return explicit block reasons.

    For broker_prefilled pricing, the value must come from the actual visible
    broker ticket, not from a guessed quote or a last-trade fallback.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return _fail("CURRENT_TIME_MUST_BE_TIMEZONE_AWARE")
    side = str(side or "").strip().upper()
    if side not in profile.sides:
        return _fail("ORDER_SIDE_NOT_ALLOWED_BY_PROFILE")
    decision = evaluate_candidate(profile, candidate, now=current)
    if not decision.eligible:
        return _fail(*decision.reason_codes)

    if broker.get("authenticated") is not True:
        return _fail("BROKER_SESSION_NOT_VERIFIED")
    if broker.get("instrument_verified") is not True:
        return _fail("BROKER_INSTRUMENT_IDENTITY_NOT_VERIFIED")
    if broker.get("instrument_active") is not True:
        return _fail("BROKER_INSTRUMENT_NOT_ACTIVE")
    if broker.get("online_order_book_verified") is not True:
        return _fail("ONLINE_ORDER_BOOK_NOT_VERIFIED")
    if broker.get("offline_order_book_verified") is not True:
        return _fail("OFFLINE_ORDER_BOOK_NOT_VERIFIED")

    channel = _select_channel(profile, broker)
    if channel is None:
        return _fail("NO_VERIFIED_ORDER_CHANNEL_AVAILABLE")

    broker_as_of = _aware_timestamp(broker.get("observed_at"))
    if broker_as_of is None:
        return _fail("BROKER_SNAPSHOT_TIMESTAMP_INVALID")
    age = (current.astimezone(timezone.utc) - broker_as_of).total_seconds()
    offline_snapshot = (
        channel == "offline" and broker.get("market_state") == "CLOSED"
    )
    maximum_snapshot_age = (
        None if offline_snapshot else profile.risk.quote_max_age_seconds
    )
    if age < 0 or (
        maximum_snapshot_age is not None and age > maximum_snapshot_age
    ):
        return _fail("BROKER_SNAPSHOT_STALE_OR_FUTURE")
    if offline_snapshot and not _positive_int(broker.get("broker_prefilled_price_rial")):
        return _fail("ORDER_PRICE_UNAVAILABLE")

    isin = str(candidate.get("isin") or "").strip().upper()
    symbol = str(candidate.get("symbol") or "").strip()
    same_symbol_orders, rows_valid = _active_orders_for_symbol(
        broker.get("active_orders"), isin
    )
    if not rows_valid:
        return _fail("ACTIVE_ORDER_BOOK_INCOMPLETE_OR_UNKNOWN")
    open_count = broker.get("open_order_count")
    daily_count = broker.get("daily_orders_count")
    if not isinstance(open_count, int) or isinstance(open_count, bool) or open_count < 0:
        return _fail("OPEN_ORDER_COUNT_UNVERIFIED")
    if not isinstance(daily_count, int) or isinstance(daily_count, bool) or daily_count < 0:
        return _fail("DAILY_ORDER_COUNT_UNVERIFIED")
    if open_count >= profile.risk.max_open_orders:
        return _fail("MAX_OPEN_ORDER_LIMIT_REACHED")
    if daily_count >= profile.risk.max_orders_per_day:
        return _fail("MAX_DAILY_ORDER_LIMIT_REACHED")
    if len(same_symbol_orders) >= profile.risk.max_open_orders_per_symbol:
        return _fail("MAX_OPEN_ORDERS_FOR_SYMBOL_REACHED")

    if profile.price_policy == "broker_prefilled":
        if channel != "offline":
            return _fail("BROKER_PREFILLED_PRICE_REQUIRES_OFFLINE_TICKET")
        price = broker.get("broker_prefilled_price_rial")
    elif profile.price_policy == "route_aware":
        if channel == "offline":
            price = broker.get("broker_prefilled_price_rial")
        else:
            price_key = (
                "broker_reference_buy_price_rial"
                if side == "BUY" else "broker_reference_sell_price_rial"
            )
            price = broker.get(price_key)
    else:
        price = profile.explicit_limit_price_rial
    if not _positive_int(price):
        return _fail("ORDER_PRICE_UNAVAILABLE")
    price = int(price)

    low = broker.get("low_allowed_price_rial")
    high = broker.get("high_allowed_price_rial")
    tick = broker.get("price_tick_size_rial")
    minimum = broker.get("min_quantity")
    maximum = broker.get("max_quantity")
    min_notional = broker.get("minimum_notional_rial")
    min_partial_sell = broker.get("minimum_partial_sell_notional_rial", 5_000_000)
    if not all(_positive_int(item) for item in (low, high, tick, minimum, maximum, min_notional)):
        return _fail("BROKER_PRICE_OR_LOT_LIMITS_INCOMPLETE")
    if side == "SELL" and not _positive_int(min_partial_sell):
        return _fail("BROKER_PARTIAL_SELL_MINIMUM_UNVERIFIED")
    if int(high) < int(low) or int(maximum) < int(minimum):
        return _fail("BROKER_PRICE_OR_LOT_LIMITS_INVALID")
    if not int(low) <= price <= int(high):
        return _fail("ORDER_PRICE_OUTSIDE_BROKER_BAND")
    if price % int(tick):
        return _fail("ORDER_PRICE_TICK_MISMATCH")

    if profile.sizing.mode == "fixed_quantity":
        quantity = profile.sizing.value
    elif side == "BUY":
        available_cash = broker.get("available_cash_toman")
        if (
            isinstance(available_cash, bool)
            or not isinstance(available_cash, (int, float))
            or not isfinite(float(available_cash))
            or float(available_cash) <= 0
        ):
            return _fail("AVAILABLE_CASH_UNVERIFIED")
        cash_after_reserve = float(available_cash) * (
            1.0 - profile.risk.cash_reserve_pct / 100.0
        )
        budget = min(
            float(profile.sizing.value),
            float(profile.risk.max_order_value_toman),
            cash_after_reserve,
        )
        divisor = price / 10.0 * (1.0 + profile.risk.fee_buffer_pct / 100.0)
        if divisor <= 0:
            return _fail("PRICE_CONVERSION_INVALID")
        quantity = floor(budget / divisor)
    else:
        return _fail("SELL_CASH_BUDGET_SIZING_NOT_SUPPORTED_USE_FIXED_QUANTITY")

    if not _positive_int(quantity):
        return _fail("CALCULATED_QUANTITY_INVALID")
    if quantity < int(minimum) or quantity > int(maximum):
        return _fail("QUANTITY_OUTSIDE_BROKER_LOT_LIMITS")

    notional_rial = price * quantity
    notional_toman = (notional_rial + 9) // 10
    required_toman = int(
        (notional_rial * (1.0 + profile.risk.fee_buffer_pct / 100.0) + 9) // 10
    )
    if side == "BUY" and notional_rial < int(min_notional):
        return _fail("ORDER_BELOW_BROKER_MINIMUM_NOTIONAL")
    if notional_toman > profile.risk.max_order_value_toman:
        return _fail("ORDER_EXCEEDS_PROFILE_MAX_ORDER_VALUE")

    if side == "BUY":
        available_cash = broker.get("available_cash_toman")
        if (
            isinstance(available_cash, bool)
            or not isinstance(available_cash, (int, float))
            or not isfinite(float(available_cash))
        ):
            return _fail("AVAILABLE_CASH_UNVERIFIED")
        cash_after_reserve = float(available_cash) * (
            1.0 - profile.risk.cash_reserve_pct / 100.0
        )
        if required_toman > cash_after_reserve:
            return _fail("ORDER_WOULD_BREACH_CASH_RESERVE")
    else:
        sellable = broker.get("sellable_quantity")
        if not isinstance(sellable, int) or isinstance(sellable, bool) or sellable < 0:
            return _fail("SELLABLE_HOLDING_UNVERIFIED")
        open_sell_quantity = sum(
            int(row.get("remaining_quantity", row.get("quantity", 0)))
            for row in same_symbol_orders
            if str(row.get("side") or "").strip().upper() == "SELL"
            and _positive_int(row.get("remaining_quantity", row.get("quantity")))
        )
        available_to_sell = max(0, sellable - open_sell_quantity)
        if available_to_sell < quantity:
            return _fail("SELLABLE_HOLDING_AFTER_OPEN_SELLS_INSUFFICIENT")
        # A sub-500k sell is allowed only when it liquidates every currently
        # sellable unit. Partial exits below the policy minimum must wait.
        if (
            notional_rial < int(min_partial_sell)
            and quantity != available_to_sell
        ):
            return _fail("PARTIAL_SELL_BELOW_MINIMUM_FULL_EXIT_REQUIRED")

    intent_material = {
        "profile_id": profile.profile_id,
        "profile_version": profile.version,
        "isin": isin,
        "side": side,
        "channel": channel,
        "price": price,
        "quantity": quantity,
        "observed_at": broker_as_of.isoformat(),
    }
    digest = hashlib.sha256(
        json.dumps(intent_material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    intent_id = digest[:24]
    idempotency_key = digest
    ttl = _positive_int(intent_ttl_seconds)
    if not ttl:
        return _fail("INTENT_TTL_INVALID")
    expires = current.astimezone(timezone.utc).timestamp() + int(intent_ttl_seconds)
    expiry = datetime.fromtimestamp(expires, timezone.utc).isoformat()

    return PlannedOrder(
        status="PREPARED_NOT_SUBMITTED",
        reason_codes=("PRETRADE_POLICY_PASSED_AWAITING_DURABLE_RESERVATION",),
        intent_id=intent_id,
        idempotency_key=idempotency_key,
        profile_id=profile.profile_id,
        profile_version=profile.version,
        symbol=symbol,
        isin=isin,
        side=side,
        channel=channel,
        price_policy=profile.price_policy,
        price_rial=price,
        quantity=int(quantity),
        estimated_notional_toman=notional_toman,
        expires_at=expiry,
        max_order_value_toman=profile.risk.max_order_value_toman,
        max_orders_per_day=profile.risk.max_orders_per_day,
        max_open_orders=profile.risk.max_open_orders,
        max_open_orders_per_symbol=profile.risk.max_open_orders_per_symbol,
        cash_reserve_pct=profile.risk.cash_reserve_pct,
        fee_buffer_pct=profile.risk.fee_buffer_pct,
    )
