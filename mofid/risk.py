"""Fail-closed position sizing for paper-trading candidates.

There is deliberately no broker order-submission code in this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, isfinite

from .costs import EquityExecutionCosts


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade_pct: float = 0.005
    max_daily_loss_pct: float = 0.015
    max_total_drawdown_pct: float = 0.20
    liquidity_reserve_pct: float = 0.15
    max_single_position_pct: float = 0.35
    max_gross_exposure_pct: float = 0.70
    max_open_positions: int = 2
    max_orders_per_day: int = 2
    min_online_buy_order_value_rial: int = 5_000_000
    execution_costs: EquityExecutionCosts = field(default_factory=EquityExecutionCosts)
    allow_live_orders: bool = False


@dataclass(frozen=True)
class BuyIntent:
    symbol: str
    quantity: int
    entry_price: float
    stop_price: float


@dataclass(frozen=True)
class AccountRiskState:
    equity: float
    available_cash: float
    daily_pnl: float
    gross_exposure: float
    open_positions: int
    orders_today: int
    duplicate_order: bool = False
    peak_equity: float | None = None


@dataclass(frozen=True)
class RiskDecision:
    risk_passed: bool
    live_approved: bool
    suggested_quantity: int
    estimated_notional: float
    estimated_max_loss: float
    reason: str


def evaluate_buy(
    intent: BuyIntent,
    state: AccountRiskState,
    limits: RiskLimits = RiskLimits(),
    *,
    entry_session_confirmed: bool = False,
) -> RiskDecision:
    """Validate a long-only entry and calculate a conservative paper size."""
    def reject(reason: str) -> RiskDecision:
        return RiskDecision(False, False, 0, 0.0, 0.0, reason)

    if not entry_session_confirmed:
        return reject("SESSION_NOT_CONFIRMED")
    if not intent.symbol.strip():
        return reject("EMPTY_SYMBOL")
    numeric_values = (
        intent.entry_price,
        intent.stop_price,
        state.equity,
        state.available_cash,
        state.daily_pnl,
        state.gross_exposure,
        limits.max_total_drawdown_pct,
        limits.risk_per_trade_pct,
        limits.max_daily_loss_pct,
        limits.max_single_position_pct,
        limits.max_gross_exposure_pct,
        limits.liquidity_reserve_pct,
    )
    if not all(isfinite(float(value)) for value in numeric_values):
        return reject("NON_FINITE_INPUT")
    if intent.quantity <= 0 or intent.entry_price <= 0:
        return reject("INVALID_QUANTITY_OR_PRICE")
    if intent.stop_price <= 0 or intent.stop_price >= intent.entry_price:
        return reject("INVALID_LONG_STOP")
    if state.equity <= 0 or state.available_cash <= 0:
        return reject("INVALID_EQUITY_OR_CASH")
    if (
        state.gross_exposure < 0
        or state.open_positions < 0
        or state.orders_today < 0
        or not 0 < limits.risk_per_trade_pct <= 0.02
        or not 0 < limits.max_daily_loss_pct <= 0.10
        or not 0 < limits.max_total_drawdown_pct <= 0.50
        or not 0 < limits.max_single_position_pct <= 1.0
        or not 0 < limits.max_gross_exposure_pct <= 1.0
        or not 0 <= limits.liquidity_reserve_pct < 1.0
        or limits.max_open_positions < 1
        or limits.max_orders_per_day < 1
        or limits.min_online_buy_order_value_rial < 0
    ):
        return reject("INVALID_ACCOUNT_STATE_OR_LIMITS")
    if state.duplicate_order:
        return reject("DUPLICATE_ORDER_BLOCKED")
    if state.peak_equity is None or not isfinite(float(state.peak_equity)) or state.peak_equity <= 0:
        return reject("PEAK_EQUITY_UNKNOWN")
    high_watermark = max(state.peak_equity, state.equity)
    drawdown_pct = max(0.0, (high_watermark - state.equity) / high_watermark)
    if drawdown_pct >= limits.max_total_drawdown_pct:
        return reject("MAX_TOTAL_DRAWDOWN_REACHED")
    if state.open_positions >= limits.max_open_positions:
        return reject("MAX_OPEN_POSITIONS")
    if state.orders_today >= limits.max_orders_per_day:
        return reject("MAX_ORDERS_PER_DAY")
    if state.daily_pnl <= -(state.equity * limits.max_daily_loss_pct):
        return reject("DAILY_LOSS_LIMIT_REACHED")

    try:
        limits.execution_costs.validate()
        effective_entry = (
            limits.execution_costs.effective_buy_price(intent.entry_price)
            * (1.0 + limits.execution_costs.buy_fee_rate)
        )
        effective_stop_proceeds = (
            limits.execution_costs.effective_sell_price(intent.stop_price)
            * (1.0 - limits.execution_costs.sell_fee_rate)
        )
    except ValueError:
        return reject("INVALID_EXECUTION_COSTS")

    # Maximum loss includes both commissions and modeled slippage.
    risk_per_share = effective_entry - effective_stop_proceeds
    risk_budget = state.equity * limits.risk_per_trade_pct
    daily_loss_room = state.equity * limits.max_daily_loss_pct + state.daily_pnl
    risk_budget = min(risk_budget, max(0.0, daily_loss_room))
    # Retain at least the configured share of total equity as immediately
    # available liquidity; the reserve is shared across all entry paths.
    spendable_cash = max(
        0.0,
        state.available_cash - state.equity * limits.liquidity_reserve_pct,
    )
    position_budget = min(
        state.equity * limits.max_single_position_pct,
        max(0.0, state.equity * limits.max_gross_exposure_pct - state.gross_exposure),
        spendable_cash,
    )

    qty_by_risk = floor(risk_budget / risk_per_share)
    qty_by_position = floor(position_budget / intent.entry_price)
    qty_by_cash = floor(spendable_cash / effective_entry)
    suggested = min(intent.quantity, qty_by_risk, qty_by_position, qty_by_cash)
    if suggested < 1:
        return reject("POSITION_SIZE_BELOW_ONE_SHARE")

    notional = suggested * intent.entry_price
    cash_required = suggested * effective_entry
    max_loss = suggested * risk_per_share
    if cash_required > spendable_cash:
        return reject("INSUFFICIENT_SPENDABLE_CASH_AFTER_RESERVE")
    if notional < limits.min_online_buy_order_value_rial:
        return reject("BELOW_MINIMUM_ONLINE_ORDER_VALUE")

    if not limits.allow_live_orders:
        return RiskDecision(
            True, False, suggested, notional, max_loss, "PAPER_ONLY_LIVE_LOCKED"
        )

    # This project has no live order adapter. This branch is a guardrail, not
    # permission to send an order; a separate reviewed adapter is still needed.
    return RiskDecision(
        True, False, suggested, notional, max_loss, "LIVE_ADAPTER_NOT_IMPLEMENTED"
    )
