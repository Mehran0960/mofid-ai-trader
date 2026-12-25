"""Fixed-notional intraday threshold signals anchored to confirmed executions.

This module is deliberately broker-agnostic. It does not authenticate, place orders,
or mutate the anchor when a signal is merely generated. The caller must persist state
and call record_execution only after an actual broker fill has been confirmed.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Literal


Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class ThresholdPolicy:
    # 200,000 toman = 2,000,000 rial.
    order_notional_rial: int = 2_000_000
    threshold_pct: Decimal = Decimal("1.0")
    max_quote_age_seconds: int = 120
    commission_rate: Decimal = Decimal("0")
    allow_buy: bool = True
    allow_sell: bool = True

    def validate(self) -> None:
        if self.order_notional_rial <= 0:
            raise ValueError("ORDER_NOTIONAL_MUST_BE_POSITIVE")
        try:
            threshold = Decimal(str(self.threshold_pct))
        except Exception as exc:
            raise ValueError("THRESHOLD_MUST_BE_POSITIVE") from exc
        if not threshold.is_finite() or threshold <= 0:
            raise ValueError("THRESHOLD_MUST_BE_POSITIVE")
        if self.max_quote_age_seconds <= 0:
            raise ValueError("MAX_QUOTE_AGE_MUST_BE_POSITIVE")
        try:
            commission = Decimal(str(self.commission_rate))
        except Exception as exc:
            raise ValueError("COMMISSION_RATE_INVALID") from exc
        if (
            not commission.is_finite()
            or commission < 0
            or commission > Decimal("0.05")
        ):
            raise ValueError("COMMISSION_RATE_INVALID")


@dataclass(frozen=True)
class InstrumentState:
    isin: str
    symbol: str
    reference_price: int | None = None
    last_fill_price: int | None = None
    last_fill_side: Side | None = None
    last_fill_order_id: str | None = None
    pending_order_id: str | None = None
    pending_side: Side | None = None
    last_fill_quantity: int = 0

    @property
    def anchor_price(self) -> int | None:
        return self.last_fill_price if self.last_fill_price is not None else self.reference_price


@dataclass(frozen=True)
class QuoteSnapshot:
    isin: str
    symbol: str
    last_price: int
    observed_at: datetime
    is_active: bool
    is_tradable: bool
    min_quantity: int
    max_quantity: int
    lot_size: int
    min_order_value_rial: int
    low_allowed_price: int
    high_allowed_price: int
    price_tick: int = 1


@dataclass(frozen=True)
class ThresholdSignal:
    action: Literal["WAIT", "SEED_REFERENCE", "BUY", "SELL"]
    reason: str
    isin: str
    symbol: str
    anchor_price: int | None = None
    current_price: int | None = None
    change_pct: Decimal | None = None
    quantity: int = 0
    notional_rial: int = 0


def _floor_to_lot(value: int, lot: int) -> int:
    return (value // lot) * lot


def evaluate_threshold(
    state: InstrumentState,
    quote: QuoteSnapshot,
    *,
    now: datetime,
    policy: ThresholdPolicy = ThresholdPolicy(),
    sellable_quantity: int,
    buying_power_rial: int,
    instrument_has_active_broker_order: bool = False,
) -> tuple[InstrumentState, ThresholdSignal]:
    """Evaluate one instrument; caller supplies exact-ISIN online/offline order state.

    If the broker reports any active or unclassified order for this ISIN, pass
    instrument_has_active_broker_order=True. No order is submitted here.
    """
    policy.validate()

    def wait(reason: str, anchor: int | None = None, change: Decimal | None = None):
        return state, ThresholdSignal(
            "WAIT", reason, state.isin, state.symbol, anchor,
            quote.last_price if quote.last_price > 0 else None, change,
        )

    if not state.isin or not state.symbol.strip():
        return wait("INSTRUMENT_IDENTITY_MISSING")
    if quote.isin != state.isin or quote.symbol != state.symbol:
        return wait("QUOTE_INSTRUMENT_MISMATCH")
    if not quote.is_active or not quote.is_tradable:
        return wait("INSTRUMENT_NOT_ACTIVE_OR_TRADABLE")
    if quote.last_price <= 0:
        return wait("INVALID_LAST_PRICE")
    if (
        now.tzinfo is None or now.utcoffset() is None
        or quote.observed_at.tzinfo is None or quote.observed_at.utcoffset() is None
    ):
        return wait("TIMEZONE_AWARE_QUOTE_REQUIRED")
    age = (now - quote.observed_at).total_seconds()
    if age < -5 or age > policy.max_quote_age_seconds:
        return wait("STALE_OR_FUTURE_QUOTE")
    if instrument_has_active_broker_order:
        return wait("BROKER_ORDER_ALREADY_PENDING", state.anchor_price)
    if state.pending_order_id:
        return wait("ORDER_ALREADY_PENDING", state.anchor_price)
    if (
        quote.min_quantity <= 0
        or quote.max_quantity < quote.min_quantity
        or quote.lot_size <= 0
        or quote.min_order_value_rial < 0
        or quote.price_tick <= 0
        or quote.low_allowed_price <= 0
        or quote.high_allowed_price < quote.low_allowed_price
        or not quote.low_allowed_price <= quote.last_price <= quote.high_allowed_price
        or quote.last_price % quote.price_tick != 0
    ):
        return wait("BROKER_INSTRUMENT_LIMITS_INVALID", state.anchor_price)

    anchor = state.anchor_price
    if anchor is None:
        seeded = replace(state, reference_price=quote.last_price)
        return seeded, ThresholdSignal(
            "SEED_REFERENCE", "INITIAL_REFERENCE_CAPTURED", state.isin,
            state.symbol, quote.last_price, quote.last_price, Decimal("0"),
        )

    if anchor <= 0:
        return wait("INVALID_REFERENCE_PRICE", anchor)

    threshold_pct = Decimal(str(policy.threshold_pct))
    commission_rate = Decimal(str(policy.commission_rate))
    change = (
        (Decimal(quote.last_price) - Decimal(anchor))
        * Decimal("100")
        / Decimal(anchor)
    )
    if change >= threshold_pct:
        side: Side = "SELL"
    elif change <= -threshold_pct:
        side = "BUY"
    else:
        return wait("WITHIN_THRESHOLD", anchor, change)

    if side == "BUY" and not policy.allow_buy:
        return wait("BUY_DISABLED", anchor, change)
    if side == "SELL" and not policy.allow_sell:
        return wait("SELL_DISABLED", anchor, change)

    quantity = _floor_to_lot(policy.order_notional_rial // quote.last_price, quote.lot_size)
    if side == "SELL":
        quantity = min(quantity, _floor_to_lot(max(0, sellable_quantity), quote.lot_size))
    else:
        effective_unit_cost = int(
            (Decimal(quote.last_price) * (Decimal("1") + commission_rate))
            .to_integral_value(rounding=ROUND_CEILING)
        )
        if effective_unit_cost <= 0:
            return wait("INVALID_EFFECTIVE_BUY_PRICE", anchor, change)
        cash_quantity = max(0, buying_power_rial) // effective_unit_cost
        quantity = min(quantity, _floor_to_lot(cash_quantity, quote.lot_size))

    if quantity < quote.min_quantity:
        return wait("ORDER_BELOW_BROKER_MINIMUM_QUANTITY", anchor, change)
    quantity = min(quantity, quote.max_quantity)
    quantity = _floor_to_lot(quantity, quote.lot_size)
    notional = quantity * quote.last_price
    if quantity < quote.min_quantity:
        return wait("ORDER_BELOW_BROKER_MINIMUM_QUANTITY", anchor, change)
    if notional < quote.min_order_value_rial:
        return wait("ORDER_BELOW_BROKER_MINIMUM_NOTIONAL", anchor, change)

    return state, ThresholdSignal(
        side, "PRICE_THRESHOLD_CROSSED", state.isin, state.symbol,
        anchor, quote.last_price, change, quantity, notional,
    )


def mark_order_pending(
    state: InstrumentState,
    *,
    order_id: str,
    side: Side,
) -> InstrumentState:
    """Persist broker acknowledgement before another signal can be processed."""
    if not order_id.strip() or side not in {"BUY", "SELL"}:
        raise ValueError("INVALID_PENDING_ORDER")
    if state.pending_order_id:
        raise ValueError("ANOTHER_ORDER_IS_ALREADY_PENDING")
    return replace(state, pending_order_id=order_id, pending_side=side)


def close_order_without_fill(state: InstrumentState, *, order_id: str) -> InstrumentState:
    """Clear a rejected/cancelled/expired order only after broker terminal status is confirmed."""
    if not order_id.strip() or state.pending_order_id != order_id:
        raise ValueError("PENDING_ORDER_ID_MISMATCH")
    if state.last_fill_order_id == order_id and state.last_fill_quantity > 0:
        raise ValueError("ORDER_HAS_CONFIRMED_PARTIAL_FILL")
    return replace(state, pending_order_id=None, pending_side=None)


def record_execution(
    state: InstrumentState,
    *,
    order_id: str,
    side: Side,
    cumulative_filled_quantity: int,
    cumulative_average_fill_price: int,
    order_terminal: bool,
) -> InstrumentState:
    """Update the anchor only from a confirmed broker execution/average fill price."""
    if side not in {"BUY", "SELL"}:
        raise ValueError("INVALID_EXECUTION_SIDE")
    if cumulative_filled_quantity <= 0 or cumulative_average_fill_price <= 0:
        raise ValueError("NO_CONFIRMED_EXECUTION")
    if not order_id.strip() or state.pending_order_id != order_id:
        raise ValueError("EXECUTION_ORDER_ID_MISMATCH")
    if state.pending_side != side:
        raise ValueError("EXECUTION_SIDE_MISMATCH")
    if (
        state.last_fill_order_id == order_id
        and cumulative_filled_quantity < state.last_fill_quantity
    ):
        raise ValueError("EXECUTION_QUANTITY_REGRESSION")
    updated = replace(
        state,
        last_fill_price=int(cumulative_average_fill_price),
        last_fill_side=side,
        last_fill_order_id=order_id,
        last_fill_quantity=int(cumulative_filled_quantity),
    )
    if order_terminal:
        return replace(updated, pending_order_id=None, pending_side=None)
    return replace(updated, pending_order_id=order_id, pending_side=side)
