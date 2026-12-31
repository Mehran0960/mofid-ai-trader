"""Deterministic policy for one weekly AYAR DCA purchase.

This module contains no broker login, network calls, UI interaction, or order
submission. It performs only calendar, quote-quality, and budget checks.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .market_sessions import SCHEDULES, market_state


TEHRAN = ZoneInfo("Asia/Tehran")
WEEKLY_BUDGET_TOMAN = 500_000
MAX_QUOTE_AGE_SECONDS = 10
MAX_SPREAD_PCT = 1.0
CASH_BUFFER_BPS = 100

# AYAR follows the shared gold/silver commodity-ETF calendar:
# Saturday-Wednesday 12:00-18:00; Thursday 12:00-15:00.
# DCA adds a five-minute safety buffer at both ends.
GOLD_SILVER_SCHEDULE = SCHEDULES["gold_silver"]
SESSION_BUFFER = timedelta(minutes=5)


class DcaPolicyError(ValueError):
    """The broker snapshot or weekly order intent failed a fail-closed check."""


@dataclass(frozen=True)
class WeeklyOrderSize:
    week_key: str
    symbol: str
    price_rial: int
    quantity: int
    notional_rial: int
    cash_buffer_rial: int
    required_cash_rial: int
    budget_rial: int
    spread_pct: float


def iran_week_key(now: datetime) -> str:
    """Return Saturday's YYYYMMDD date for the Tehran trading week."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise DcaPolicyError("TIMEZONE_AWARE_DATETIME_REQUIRED")
    local = now.astimezone(TEHRAN)
    days_since_saturday = (local.weekday() - 5) % 7
    start = local.date() - timedelta(days=days_since_saturday)
    return start.strftime("%Y%m%d")


def is_dca_evaluation_window(now: datetime) -> bool:
    """Allow checks only inside the shared AYAR session with safety buffers."""
    if now.tzinfo is None or now.utcoffset() is None:
        return False
    local = now.astimezone(TEHRAN)
    if market_state("gold_silver", local) != "OPEN":
        return False

    open_after_buffer = (
        datetime.combine(local.date(), GOLD_SILVER_SCHEDULE.open_start, tzinfo=TEHRAN)
        + SESSION_BUFFER
    ).time()
    if local.weekday() == 3:
        close_time = GOLD_SILVER_SCHEDULE.thursday_close or GOLD_SILVER_SCHEDULE.close
    else:
        close_time = GOLD_SILVER_SCHEDULE.close
    close_before_buffer = (
        datetime.combine(local.date(), close_time, tzinfo=TEHRAN)
        - SESSION_BUFFER
    ).time()
    local_clock = local.time().replace(tzinfo=None)
    return open_after_buffer <= local_clock <= close_before_buffer


def weekly_attempt_is_blocked(
    *,
    now: datetime,
    state_week_key: str | None,
    state_status: str | None,
) -> bool:
    """Block duplicate or uncertain weekly order attempts.

    Only pre-submit outcomes may be retried on another trading day in the same
    Iran week. Any state suggesting a click or broker-side order blocks.
    """
    if not state_week_key or state_week_key != iran_week_key(now):
        return False
    status = str(state_status or "").strip().upper()
    return status not in {"", "NOT_ATTEMPTED", "PRECHECK_BLOCKED", "NO_VALID_QUOTE"}


def calculate_weekly_order(
    *,
    now: datetime,
    symbol: str,
    best_ask_rial: int,
    best_bid_rial: int,
    quote_age_seconds: float,
    low_allowed_price_rial: int,
    high_allowed_price_rial: int,
    price_tick_size_rial: int,
    min_quantity: int,
    max_quantity: int,
    available_cash_rial: int,
    budget_toman: int = WEEKLY_BUDGET_TOMAN,
) -> WeeklyOrderSize:
    """Size a single limit BUY within the fixed weekly all-in budget.

    The best ask is used as the limit price; the price is never escalated.
    A 1% cash buffer is held inside the budget for fees/rounding uncertainty.
    """
    if not is_dca_evaluation_window(now):
        raise DcaPolicyError("OUTSIDE_REGULAR_TEHRAN_MARKET_WINDOW")
    if symbol.strip() != "عیار":
        raise DcaPolicyError("UNEXPECTED_DCA_SYMBOL")
    integer_values = (
        best_ask_rial, best_bid_rial, low_allowed_price_rial,
        high_allowed_price_rial, price_tick_size_rial, min_quantity,
        max_quantity, available_cash_rial, budget_toman,
    )
    if any(isinstance(v, bool) or not isinstance(v, int) for v in integer_values):
        raise DcaPolicyError("NON_INTEGER_BROKER_VALUE")
    if min(integer_values) < 0:
        raise DcaPolicyError("NEGATIVE_BROKER_VALUE")
    if best_ask_rial <= 0 or best_bid_rial <= 0 or best_bid_rial > best_ask_rial:
        raise DcaPolicyError("INVALID_BEST_BID_ASK")
    if quote_age_seconds < 0 or not math.isfinite(float(quote_age_seconds)):
        raise DcaPolicyError("INVALID_QUOTE_AGE")
    if quote_age_seconds > MAX_QUOTE_AGE_SECONDS:
        raise DcaPolicyError("STALE_BROKER_QUOTE")
    spread_pct = (best_ask_rial - best_bid_rial) * 100.0 / best_ask_rial
    if spread_pct > MAX_SPREAD_PCT:
        raise DcaPolicyError("SPREAD_TOO_WIDE")
    if (
        low_allowed_price_rial <= 0
        or high_allowed_price_rial < low_allowed_price_rial
        or not low_allowed_price_rial <= best_ask_rial <= high_allowed_price_rial
    ):
        raise DcaPolicyError("ASK_OUTSIDE_BROKER_PRICE_BAND")
    if price_tick_size_rial <= 0 or best_ask_rial % price_tick_size_rial:
        raise DcaPolicyError("ASK_PRICE_TICK_INVALID")
    if min_quantity <= 0 or max_quantity < min_quantity:
        raise DcaPolicyError("BROKER_LOT_LIMITS_INVALID")
    if budget_toman <= 0 or budget_toman > WEEKLY_BUDGET_TOMAN:
        raise DcaPolicyError("WEEKLY_BUDGET_ABOVE_HARD_CAP")
    if available_cash_rial < 0:
        raise DcaPolicyError("AVAILABLE_CASH_INVALID")

    budget_rial = budget_toman * 10
    # Budget is all-in: the 1% cash buffer cannot be spent on units.
    unit_cost_with_buffer = best_ask_rial * (10_000 + CASH_BUFFER_BPS)
    quantity = min(max_quantity, (budget_rial * 10_000) // unit_cost_with_buffer)
    if quantity < min_quantity:
        raise DcaPolicyError("WEEKLY_BUDGET_BELOW_BROKER_MINIMUM")
    notional = quantity * best_ask_rial
    buffered_cost = (notional * CASH_BUFFER_BPS + 9_999) // 10_000
    required = notional + buffered_cost
    if required > budget_rial:
        raise DcaPolicyError("WEEKLY_BUDGET_CAP_EXCEEDED")
    if available_cash_rial < required:
        raise DcaPolicyError("INSUFFICIENT_AVAILABLE_CASH")
    return WeeklyOrderSize(
        week_key=iran_week_key(now),
        symbol=symbol,
        price_rial=best_ask_rial,
        quantity=quantity,
        notional_rial=notional,
        cash_buffer_rial=buffered_cost,
        required_cash_rial=required,
        budget_rial=budget_rial,
        spread_pct=spread_pct,
    )
