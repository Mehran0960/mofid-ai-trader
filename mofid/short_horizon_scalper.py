"""Paper-only short-horizon scalper with session-aware trend filters.

For equities, the regular session is shorter than four clock hours. Therefore
this policy never invents a four-hour intraday trend: it uses the current
session's one-hour price path plus a separate trend computed from completed
daily sessions. This module emits intents only and cannot place orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence


@dataclass(frozen=True)
class Quote:
    timestamp: float
    price: float
    spread_pct: float = 0.0
    session_id: str = ""


@dataclass(frozen=True)
class ScalperConfig:
    order_value_rial: int = 2_000_000  # 200,000 toman; paper sizing only
    interval_seconds: int = 15 * 60
    max_quote_age_seconds: int = 20 * 60
    cooldown_seconds: int = 45 * 60
    min_samples: int = 5
    pullback_1h_pct: float = 0.60
    min_completed_session_trend_pct: float = 0.10
    max_spread_pct: float = 1.50
    estimated_round_trip_cost_pct: float = 1.30
    min_net_profit_pct: float = 0.70
    stop_loss_pct: float = 2.50
    max_daily_entries: int = 2


@dataclass(frozen=True)
class ScalperIntent:
    action: str
    reason: str
    value_rial: int = 0
    quantity: int = 0
    net_return_pct: float | None = None


def _pct(a: float, b: float) -> float | None:
    if a <= 0 or b <= 0:
        return None
    return (a / b - 1.0) * 100.0


def _one_hour_reference(quotes: Sequence[Quote], latest: Quote) -> Quote | None:
    candidates = [
        quote for quote in quotes
        if 45 * 60 <= latest.timestamp - quote.timestamp <= 75 * 60
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda quote: abs(
        (latest.timestamp - quote.timestamp) - 60 * 60
    ))


def evaluate_scalper(
    quotes: Sequence[Quote],
    *,
    now: float,
    market_class: str,
    cash_rial: int,
    quantity: int,
    average_cost: float,
    completed_sessions_trend_pct: float | None = None,
    last_trade_at: float = 0.0,
    entries_today: int = 0,
    config: ScalperConfig = ScalperConfig(),
) -> ScalperIntent:
    """Return BUY/SELL/WAIT for one instrument; never authorizes execution.

    completed_sessions_trend_pct must be computed from fully completed daily
    sessions only (for example, latest completed close vs close five sessions
    earlier). Quotes from different session_id values are never combined.
    """
    if market_class not in {"equity", "gold_silver", "agriculture"}:
        return ScalperIntent("WAIT", "ASSET_CLASS_NOT_ENABLED")
    if not isfinite(now) or now <= 0 or not quotes:
        return ScalperIntent("WAIT", "NO_VALID_TIME_OR_QUOTES")

    ordered = sorted(quotes, key=lambda quote: quote.timestamp)
    if any(
        not isfinite(quote.timestamp) or not isfinite(quote.price)
        or quote.price <= 0 or not isfinite(quote.spread_pct)
        or quote.spread_pct < 0 or not quote.session_id.strip()
        for quote in ordered
    ):
        return ScalperIntent("WAIT", "INVALID_OR_UNSCOPED_QUOTE")

    latest = ordered[-1]
    age = now - latest.timestamp
    if age < 0 or age > config.max_quote_age_seconds:
        return ScalperIntent("WAIT", "STALE_OR_FUTURE_QUOTE")
    if latest.spread_pct > config.max_spread_pct:
        return ScalperIntent("WAIT", "SPREAD_TOO_WIDE")

    # Restrict all intraday comparisons to the latest market session.
    session_quotes: list[Quote] = []
    for quote in ordered:
        if quote.session_id == latest.session_id:
            if session_quotes and quote.timestamp == session_quotes[-1].timestamp:
                session_quotes[-1] = quote
            else:
                session_quotes.append(quote)

    # Portfolio exits may be evaluated with one fresh quote; they do not
    # depend on an unavailable four-hour or prior-session intraday baseline.
    if quantity > 0 and isfinite(average_cost) and average_cost > 0:
        gross = _pct(latest.price, average_cost)
        if gross is not None:
            net = gross - config.estimated_round_trip_cost_pct
            if gross <= -config.stop_loss_pct:
                return ScalperIntent(
                    "SELL", "PAPER_STOP_LOSS", quantity=quantity,
                    net_return_pct=round(net, 3),
                )
            if net >= config.min_net_profit_pct:
                return ScalperIntent(
                    "SELL", "COST_AWARE_PARTIAL_PROFIT",
                    quantity=max(1, quantity // 3),
                    net_return_pct=round(net, 3),
                )

    if len(session_quotes) < config.min_samples:
        return ScalperIntent("WAIT", "INSUFFICIENT_CURRENT_SESSION_HISTORY")
    one_hour_ref = _one_hour_reference(session_quotes, latest)
    if one_hour_ref is None:
        return ScalperIntent("WAIT", "NO_ONE_HOUR_REFERENCE_IN_CURRENT_SESSION")

    one_hour_change = _pct(latest.price, one_hour_ref.price)
    if one_hour_change is None:
        return ScalperIntent("WAIT", "INVALID_REFERENCE_PRICE")

    # Existing positions can reduce exposure when the current session breaks
    # down; never mix the previous session's close with today's intraday path.
    if quantity > 0 and one_hour_change <= -config.pullback_1h_pct:
        if (
            completed_sessions_trend_pct is not None
            and isfinite(completed_sessions_trend_pct)
            and completed_sessions_trend_pct < 0
        ):
            return ScalperIntent(
                "SELL", "CURRENT_SESSION_AND_MULTISESSION_MOMENTUM_BREAKDOWN",
                quantity=max(1, quantity // 3),
                net_return_pct=round(
                    _pct(latest.price, average_cost) - config.estimated_round_trip_cost_pct,
                    3,
                ) if average_cost > 0 else None,
            )

    if last_trade_at and now - last_trade_at < config.cooldown_seconds:
        return ScalperIntent("WAIT", "PER_SYMBOL_COOLDOWN")
    if entries_today >= config.max_daily_entries:
        return ScalperIntent("WAIT", "DAILY_ENTRY_LIMIT")

    # The broader trend comes from completed daily candles, not a fictional
    # four-hour continuous session. Missing daily context means no new entry.
    if completed_sessions_trend_pct is None or not isfinite(completed_sessions_trend_pct):
        return ScalperIntent("WAIT", "COMPLETED_SESSION_TREND_UNAVAILABLE")
    if completed_sessions_trend_pct < config.min_completed_session_trend_pct:
        return ScalperIntent("WAIT", "MULTISESSION_TREND_NOT_POSITIVE")

    # Require two consecutive non-declining observations as a small reversal
    # confirmation after the pullback, rather than buying a falling quote.
    if len(session_quotes) < 3:
        return ScalperIntent("WAIT", "INSUFFICIENT_RECOVERY_CONFIRMATION")
    recovery = (
        latest.price > session_quotes[-2].price
        and session_quotes[-2].price >= session_quotes[-3].price
    )
    if one_hour_change > -config.pullback_1h_pct or not recovery:
        return ScalperIntent("WAIT", "NO_CONFIRMED_PULLBACK_RECOVERY")

    value = min(config.order_value_rial, max(0, int(cash_rial)))
    value = (value // 10_000) * 10_000
    if value <= 0:
        return ScalperIntent("WAIT", "INSUFFICIENT_CASH")
    unit_price = int(latest.price)
    if unit_price <= 0:
        return ScalperIntent("WAIT", "INVALID_ORDER_PRICE")
    order_quantity = value // unit_price
    if order_quantity <= 0:
        return ScalperIntent("WAIT", "ORDER_VALUE_BELOW_ONE_UNIT")
    return ScalperIntent(
        "BUY", "CURRENT_SESSION_PULLBACK_WITH_COMPLETED_SESSION_TREND",
        value_rial=order_quantity * unit_price,
        quantity=order_quantity,
    )
