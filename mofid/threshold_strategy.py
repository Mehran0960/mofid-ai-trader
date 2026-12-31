"""Fee-aware mixed-horizon threshold signals for Mofid cash-market instruments.

Pure decision logic only: this module never authenticates or submits, amends, or
cancels broker orders. Callers must supply fresh verified account/order data.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING
from typing import Literal
from zoneinfo import ZoneInfo

from .costs import EquityExecutionCosts

TEHRAN = ZoneInfo("Asia/Tehran")
Side = Literal["BUY", "SELL"]
Horizon = Literal["INTRADAY", "SWING"]


@dataclass(frozen=True)
class ThresholdPolicy:
    order_notional_rial: int = 10_000_000  # 1,000,000 toman
    intraday_threshold_pct: Decimal = Decimal("2.0")
    swing_threshold_pct: Decimal = Decimal("3.0")
    minimum_net_cycle_edge_pct: Decimal = Decimal("0.25")
    max_adverse_move_pct: Decimal = Decimal("5.0")
    max_quote_age_seconds: int = 120
    max_reference_age_days: int = 20
    max_position_fraction: Decimal = Decimal("0.35")
    max_gross_exposure_fraction: Decimal = Decimal("0.70")
    liquidity_reserve_fraction: Decimal = Decimal("0.15")
    max_spread_pct: Decimal = Decimal("1.0")
    execution_costs: EquityExecutionCosts = field(default_factory=EquityExecutionCosts)
    allow_buy: bool = True
    allow_sell: bool = True

    def validate(self) -> None:
        if self.order_notional_rial <= 0:
            raise ValueError("ORDER_NOTIONAL_MUST_BE_POSITIVE")
        if self.max_quote_age_seconds <= 0 or self.max_reference_age_days <= 0:
            raise ValueError("TIME_LIMITS_MUST_BE_POSITIVE")
        values = {
            "INTRADAY_THRESHOLD": Decimal(str(self.intraday_threshold_pct)),
            "SWING_THRESHOLD": Decimal(str(self.swing_threshold_pct)),
            "MIN_NET_CYCLE_EDGE": Decimal(str(self.minimum_net_cycle_edge_pct)),
            "MAX_ADVERSE_MOVE": Decimal(str(self.max_adverse_move_pct)),
            "MAX_POSITION_FRACTION": Decimal(str(self.max_position_fraction)),
            "MAX_GROSS_EXPOSURE_FRACTION": Decimal(str(self.max_gross_exposure_fraction)),
            "LIQUIDITY_RESERVE_FRACTION": Decimal(str(self.liquidity_reserve_fraction)),
            "MAX_SPREAD_PCT": Decimal(str(self.max_spread_pct)),
        }
        if any(not value.is_finite() or value < 0 for value in values.values()):
            raise ValueError("THRESHOLD_POLICY_CONTAINS_INVALID_NUMBER")
        if values["INTRADAY_THRESHOLD"] <= 0 or values["SWING_THRESHOLD"] <= 0:
            raise ValueError("PRICE_THRESHOLDS_MUST_BE_POSITIVE")
        if values["MAX_ADVERSE_MOVE"] <= 0:
            raise ValueError("MAX_ADVERSE_MOVE_INVALID")
        if not 0 < values["MAX_POSITION_FRACTION"] <= 1:
            raise ValueError("MAX_POSITION_FRACTION_INVALID")
        if not 0 < values["MAX_GROSS_EXPOSURE_FRACTION"] <= 1:
            raise ValueError("MAX_GROSS_EXPOSURE_FRACTION_INVALID")
        if not 0 <= values["LIQUIDITY_RESERVE_FRACTION"] < 1:
            raise ValueError("LIQUIDITY_RESERVE_FRACTION_INVALID")
        if values["MAX_SPREAD_PCT"] <= 0:
            raise ValueError("MAX_SPREAD_PCT_INVALID")
        self.execution_costs.validate()


@dataclass(frozen=True)
class InstrumentState:
    isin: str
    symbol: str
    reference_price: int | None = None
    reference_at: datetime | None = None
    position_cost_basis_price: int | None = None
    position_cost_basis_at: datetime | None = None
    last_fill_price: int | None = None
    last_fill_side: Side | None = None
    last_fill_order_id: str | None = None
    last_fill_at: datetime | None = None
    pending_order_id: str | None = None
    pending_side: Side | None = None
    last_fill_quantity: int = 0

    @property
    def anchor_price(self) -> int | None:
        if self.position_cost_basis_price is not None:
            return self.position_cost_basis_price
        if self.last_fill_side == "BUY" and self.last_fill_price is not None:
            return self.last_fill_price
        if self.reference_price is not None:
            return self.reference_price
        return self.last_fill_price if self.last_fill_side == "SELL" else None

    @property
    def anchor_at(self) -> datetime | None:
        if self.position_cost_basis_at is not None:
            return self.position_cost_basis_at
        if self.last_fill_side == "BUY" and self.last_fill_at is not None:
            return self.last_fill_at
        if self.reference_at is not None:
            return self.reference_at
        return self.last_fill_at if self.last_fill_side == "SELL" else None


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
    spread_pct: Decimal | float | None
    price_tick: int = 1


@dataclass(frozen=True)
class ThresholdSignal:
    action: Literal["WAIT", "SEED_REFERENCE", "BUY", "SELL"]
    reason: str
    isin: str
    symbol: str
    horizon: Horizon | None = None
    anchor_price: int | None = None
    current_price: int | None = None
    change_pct: Decimal | None = None
    trigger_pct: Decimal | None = None
    estimated_round_trip_cost_pct: Decimal | None = None
    quantity: int = 0
    notional_rial: int = 0


def _floor_to_lot(value: int, lot: int) -> int:
    return (value // lot) * lot


def _aware(value: datetime | None) -> bool:
    return value is not None and value.tzinfo is not None and value.utcoffset() is not None


def _cost_floor_pct(policy: ThresholdPolicy, spread_pct: Decimal) -> Decimal:
    costs = policy.execution_costs
    buy_slippage = Decimal(str(costs.buy_slippage_bps)) / Decimal("10000")
    sell_slippage = Decimal(str(costs.sell_slippage_bps)) / Decimal("10000")
    buy_factor = (Decimal("1") + buy_slippage) * (Decimal("1") + Decimal(str(costs.buy_fee_rate)))
    sell_factor = (Decimal("1") - sell_slippage) * (Decimal("1") - Decimal(str(costs.sell_fee_rate)))
    spread_factor = Decimal("1") + spread_pct / Decimal("100")
    required_net = Decimal("1") + Decimal(str(policy.minimum_net_cycle_edge_pct)) / Decimal("100")
    return (buy_factor * spread_factor * required_net / sell_factor - Decimal("1")) * Decimal("100")


def _horizon(anchor_at: datetime, now: datetime) -> Horizon:
    return "INTRADAY" if anchor_at.astimezone(TEHRAN).date() == now.astimezone(TEHRAN).date() else "SWING"


def evaluate_threshold(
    state: InstrumentState,
    quote: QuoteSnapshot,
    *,
    now: datetime,
    held_quantity: int | None,
    sellable_quantity: int | None,
    buying_power_rial: int | None,
    account_equity_rial: int | None,
    current_symbol_value_rial: int | None,
    current_gross_exposure_rial: int | None,
    policy: ThresholdPolicy = ThresholdPolicy(),
    broker_has_active_or_unknown_order: bool = False,
) -> tuple[InstrumentState, ThresholdSignal]:
    """Build a signal from fresh quote, account, exposure and order-book evidence.

    BUY is allowed only with verified zero holdings. Existing positions are never
    averaged down. SELL is capped by both broker sellable quantity and holdings.
    Unknown or active broker orders block this instrument.
    """
    policy.validate()

    def wait(reason: str, *, anchor: int | None = None, change: Decimal | None = None,
             horizon: Horizon | None = None, trigger: Decimal | None = None) -> tuple[InstrumentState, ThresholdSignal]:
        return state, ThresholdSignal(
            "WAIT", reason, state.isin, state.symbol, horizon, anchor,
            quote.last_price if quote.last_price > 0 else None, change, trigger,
        )

    if not state.isin or not state.symbol.strip():
        return wait("INSTRUMENT_IDENTITY_MISSING")
    if quote.isin != state.isin or quote.symbol != state.symbol:
        return wait("QUOTE_INSTRUMENT_MISMATCH")
    if not quote.is_active or not quote.is_tradable:
        return wait("INSTRUMENT_NOT_ACTIVE_OR_TRADABLE")
    if quote.last_price <= 0:
        return wait("INVALID_LAST_PRICE")
    if not _aware(now) or not _aware(quote.observed_at):
        return wait("TIMEZONE_AWARE_QUOTE_REQUIRED")
    age = (now - quote.observed_at).total_seconds()
    if age < -5 or age > policy.max_quote_age_seconds:
        return wait("STALE_OR_FUTURE_QUOTE")
    if quote.spread_pct is None:
        return wait("SPREAD_NOT_VERIFIED")
    try:
        spread = Decimal(str(quote.spread_pct))
    except Exception:
        return wait("SPREAD_NOT_VERIFIED")
    if not spread.is_finite() or spread < 0 or spread > Decimal(str(policy.max_spread_pct)):
        return wait("SPREAD_TOO_WIDE_OR_INVALID")

    if held_quantity is None or held_quantity < 0:
        return wait("HOLDINGS_NOT_VERIFIED")
    if held_quantity > 0 and (sellable_quantity is None or sellable_quantity < 0):
        return wait("SELLABLE_QUANTITY_NOT_VERIFIED")
    if held_quantity == 0:
        if buying_power_rial is None or buying_power_rial < 0:
            return wait("BUYING_POWER_NOT_VERIFIED")
        if account_equity_rial is None or account_equity_rial <= 0:
            return wait("ACCOUNT_EQUITY_NOT_VERIFIED")
        if current_symbol_value_rial is None or current_symbol_value_rial < 0:
            return wait("SYMBOL_EXPOSURE_NOT_VERIFIED")
        if current_gross_exposure_rial is None or current_gross_exposure_rial < 0:
            return wait("GROSS_EXPOSURE_NOT_VERIFIED")
        if current_symbol_value_rial > 0:
            return wait("SYMBOL_EXPOSURE_CONFLICTS_WITH_ZERO_HOLDINGS")
    if broker_has_active_or_unknown_order:
        return wait("BROKER_ORDER_ALREADY_PENDING", anchor=state.anchor_price)
    if state.pending_order_id:
        return wait("ORDER_ALREADY_PENDING", anchor=state.anchor_price)

    if (
        quote.min_quantity <= 0 or quote.max_quantity < quote.min_quantity
        or quote.lot_size <= 0 or quote.min_order_value_rial < 0
        or quote.price_tick <= 0 or quote.low_allowed_price <= 0
        or quote.high_allowed_price < quote.low_allowed_price
        or not quote.low_allowed_price <= quote.last_price <= quote.high_allowed_price
        or quote.last_price % quote.price_tick != 0
    ):
        return wait("BROKER_INSTRUMENT_LIMITS_INVALID", anchor=state.anchor_price)

    if held_quantity > 0:
        anchor = state.position_cost_basis_price
        anchor_at = state.position_cost_basis_at
        if anchor is None and state.last_fill_side == "BUY":
            anchor = state.last_fill_price
            anchor_at = state.last_fill_at
    else:
        anchor = state.reference_price
        anchor_at = state.reference_at
        if anchor is None and state.last_fill_side == "SELL":
            anchor = state.last_fill_price
            anchor_at = state.last_fill_at

    if anchor is None or anchor_at is None:
        if held_quantity > 0:
            return wait("POSITION_COST_BASIS_UNVERIFIED")
        seeded = replace(state, reference_price=quote.last_price, reference_at=now)
        return seeded, ThresholdSignal(
            "SEED_REFERENCE", "INITIAL_REFERENCE_CAPTURED", state.isin,
            state.symbol, "INTRADAY", quote.last_price, quote.last_price, Decimal("0"),
        )
    if anchor <= 0 or not _aware(anchor_at):
        return wait("INVALID_REFERENCE_STATE", anchor=anchor)
    if anchor_at > now + timedelta(seconds=5):
        return wait("REFERENCE_TIMESTAMP_IN_FUTURE", anchor=anchor)
    reference_age_days = (now.astimezone(TEHRAN).date() - anchor_at.astimezone(TEHRAN).date()).days
    if reference_age_days < 0 or reference_age_days > policy.max_reference_age_days:
        return wait("REFERENCE_TOO_OLD_OR_FUTURE", anchor=anchor)

    horizon = _horizon(anchor_at, now)
    configured = policy.intraday_threshold_pct if horizon == "INTRADAY" else policy.swing_threshold_pct
    trigger = max(Decimal(str(configured)), _cost_floor_pct(policy, spread))
    change = (Decimal(quote.last_price) - Decimal(anchor)) * Decimal("100") / Decimal(anchor)

    if held_quantity == 0:
        if not policy.allow_buy:
            return wait("BUY_DISABLED", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
        if change > -trigger:
            return wait("WITHIN_BUY_THRESHOLD", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
        side: Side = "BUY"
    else:
        if not policy.allow_sell:
            return wait("SELL_DISABLED", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
        if change <= -Decimal(str(policy.max_adverse_move_pct)):
            side = "SELL"
        elif change < trigger:
            return wait("WITHIN_SELL_OR_STOP_THRESHOLD", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
        else:
            side = "SELL"

    if side == "BUY":
        equity = int(account_equity_rial or 0)
        position_cap = int(Decimal(equity) * Decimal(str(policy.max_position_fraction)))
        gross_cap = int(Decimal(equity) * Decimal(str(policy.max_gross_exposure_fraction)))
        reserve = int(Decimal(equity) * Decimal(str(policy.liquidity_reserve_fraction)))
        position_room = max(0, position_cap - int(current_symbol_value_rial or 0))
        gross_room = max(0, gross_cap - int(current_gross_exposure_rial or 0))
        cash_room = max(0, int(buying_power_rial or 0) - reserve)
        desired_notional = min(policy.order_notional_rial, position_room, gross_room, cash_room)
        effective_unit_cost = int((
            Decimal(quote.last_price)
            * (Decimal("1") + Decimal(str(policy.execution_costs.buy_slippage_bps)) / Decimal("10000"))
            * (Decimal("1") + Decimal(str(policy.execution_costs.buy_fee_rate)))
            * (Decimal("1") + spread / Decimal("100"))
        ).to_integral_value(rounding=ROUND_CEILING))
        if effective_unit_cost <= 0:
            return wait("INVALID_EFFECTIVE_BUY_PRICE", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
        qty_by_notional = desired_notional // quote.last_price
        qty_by_cash = (buying_power_rial or 0) // effective_unit_cost
        quantity = _floor_to_lot(min(qty_by_notional, qty_by_cash, quote.max_quantity), quote.lot_size)
        minimum_notional = max(
            quote.min_order_value_rial,
            policy.execution_costs.min_online_buy_order_value_rial,
        )
    else:
        quantity = _floor_to_lot(min(int(sellable_quantity or 0), int(held_quantity or 0), quote.max_quantity), quote.lot_size)
        minimum_notional = quote.min_order_value_rial

    if quantity < quote.min_quantity:
        return wait("ORDER_BELOW_BROKER_MINIMUM_QUANTITY", anchor=anchor, change=change, horizon=horizon, trigger=trigger)
    notional = quantity * quote.last_price
    if notional < minimum_notional:
        return wait("ORDER_BELOW_BROKER_MINIMUM_NOTIONAL", anchor=anchor, change=change, horizon=horizon, trigger=trigger)

    reason = "STOP_LOSS_TRIGGERED" if side == "SELL" and change <= -Decimal(str(policy.max_adverse_move_pct)) else "PRICE_THRESHOLD_CROSSED"
    cost_pct = Decimal(str(policy.execution_costs.estimated_round_trip_cost_rate * 100)) + spread
    return state, ThresholdSignal(
        side, reason, state.isin, state.symbol, horizon, anchor, quote.last_price,
        change, trigger, cost_pct, quantity, notional,
    )


def mark_order_pending(state: InstrumentState, *, order_id: str, side: Side) -> InstrumentState:
    if not order_id.strip() or side not in {"BUY", "SELL"}:
        raise ValueError("INVALID_PENDING_ORDER")
    if state.pending_order_id:
        raise ValueError("ANOTHER_ORDER_IS_ALREADY_PENDING")
    return replace(state, pending_order_id=order_id, pending_side=side, last_fill_quantity=0)


def close_order_without_fill(state: InstrumentState, *, order_id: str) -> InstrumentState:
    if not order_id.strip() or state.pending_order_id != order_id:
        raise ValueError("PENDING_ORDER_ID_MISMATCH")
    if state.last_fill_order_id == order_id and state.last_fill_quantity > 0:
        raise ValueError("ORDER_HAS_CONFIRMED_PARTIAL_FILL")
    return replace(state, pending_order_id=None, pending_side=None, last_fill_quantity=0)


def record_execution(
    state: InstrumentState,
    *,
    order_id: str,
    side: Side,
    cumulative_filled_quantity: int,
    cumulative_average_fill_price: int,
    filled_at: datetime,
    order_terminal: bool,
    remaining_position_quantity: int | None = None,
) -> InstrumentState:
    """Apply a broker-confirmed cumulative fill without corrupting remaining basis."""
    if side not in {"BUY", "SELL"}:
        raise ValueError("INVALID_EXECUTION_SIDE")
    if cumulative_filled_quantity <= 0 or cumulative_average_fill_price <= 0:
        raise ValueError("NO_CONFIRMED_EXECUTION")
    if not _aware(filled_at):
        raise ValueError("TIMEZONE_AWARE_FILL_TIME_REQUIRED")
    if filled_at > datetime.now(filled_at.tzinfo) + timedelta(minutes=5):
        raise ValueError("FILL_TIMESTAMP_IN_FUTURE")
    if not order_id.strip() or state.pending_order_id != order_id:
        raise ValueError("EXECUTION_ORDER_ID_MISMATCH")
    if state.pending_side != side:
        raise ValueError("EXECUTION_SIDE_MISMATCH")
    if state.last_fill_order_id == order_id and cumulative_filled_quantity < state.last_fill_quantity:
        raise ValueError("EXECUTION_QUANTITY_REGRESSION")
    if side == "SELL" and order_terminal:
        if remaining_position_quantity is None or remaining_position_quantity < 0:
            raise ValueError("REMAINING_POSITION_QUANTITY_NOT_VERIFIED")

    updated = replace(
        state,
        last_fill_price=int(cumulative_average_fill_price),
        last_fill_side=side,
        last_fill_order_id=order_id,
        last_fill_at=filled_at,
        last_fill_quantity=int(cumulative_filled_quantity),
    )
    if side == "BUY":
        updated = replace(
            updated,
            position_cost_basis_price=int(cumulative_average_fill_price),
            position_cost_basis_at=filled_at,
            reference_price=None,
            reference_at=None,
        )
    elif order_terminal and remaining_position_quantity == 0:
        updated = replace(
            updated,
            position_cost_basis_price=None,
            position_cost_basis_at=None,
            reference_price=int(cumulative_average_fill_price),
            reference_at=filled_at,
        )

    if order_terminal:
        return replace(updated, pending_order_id=None, pending_side=None)
    return replace(updated, pending_order_id=order_id, pending_side=side)
