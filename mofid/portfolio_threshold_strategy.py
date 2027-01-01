"""Two-sided portfolio threshold signal using the prior session's close.

This module emits a side-specific signal only for an instrument confirmed to be
held in the user's portfolio. It is intentionally pure and never submits.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


DEFAULT_THRESHOLD_PCT = 2.0
DEFAULT_ORDER_VALUE_TOMAN = 200_000


@dataclass(frozen=True)
class PortfolioThresholdDecision:
    side: str | None
    reason_code: str
    daily_change_pct: float | None
    target_value_toman: int
    reference_basis: str = "PREVIOUS_TRADING_SESSION_CLOSE"


def calculate_daily_change_pct(current_price: int | float, previous_session_close: int | float) -> float:
    """Calculate percentage change from the previous completed session close."""
    for value in (current_price, previous_session_close):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("PRICE_REFERENCE_INVALID")
        if not isfinite(float(value)) or float(value) <= 0:
            raise ValueError("PRICE_REFERENCE_INVALID")
    return (float(current_price) / float(previous_session_close) - 1.0) * 100.0


def evaluate_portfolio_threshold(
    *,
    held_in_portfolio: bool,
    current_price: int | float,
    previous_session_close: int | float,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    target_value_toman: int = DEFAULT_ORDER_VALUE_TOMAN,
) -> PortfolioThresholdDecision:
    """Buy at or below -2%, sell at or above +2%, otherwise hold."""
    if held_in_portfolio is not True:
        return PortfolioThresholdDecision(None, "INSTRUMENT_NOT_HELD_IN_PORTFOLIO", None, target_value_toman)
    if (
        isinstance(threshold_pct, bool)
        or not isinstance(threshold_pct, (int, float))
        or not isfinite(float(threshold_pct))
        or float(threshold_pct) <= 0
    ):
        return PortfolioThresholdDecision(None, "THRESHOLD_INVALID", None, target_value_toman)
    if isinstance(target_value_toman, bool) or not isinstance(target_value_toman, int) or target_value_toman <= 0:
        return PortfolioThresholdDecision(None, "ORDER_TARGET_INVALID", None, target_value_toman)
    try:
        change = calculate_daily_change_pct(current_price, previous_session_close)
    except ValueError:
        return PortfolioThresholdDecision(None, "PREVIOUS_SESSION_CLOSE_OR_CURRENT_PRICE_UNAVAILABLE", None, target_value_toman)
    if change <= -float(threshold_pct):
        return PortfolioThresholdDecision("BUY", "DAILY_CHANGE_AT_OR_BELOW_NEGATIVE_THRESHOLD", change, target_value_toman)
    if change >= float(threshold_pct):
        return PortfolioThresholdDecision("SELL", "DAILY_CHANGE_AT_OR_ABOVE_POSITIVE_THRESHOLD", change, target_value_toman)
    return PortfolioThresholdDecision(None, "DAILY_CHANGE_INSIDE_THRESHOLD_BAND", change, target_value_toman)
