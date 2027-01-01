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


ROUND_TRIP_FEES_PCT = {
    # Current published round-trip fee schedules; equity is the conservative
    # ordinary-share rate. Equity ETFs can pass an explicit lower override.
    "equity": 1.2512,
    "equity_fund": 0.4695,
    "gold_silver": 0.24,
}


@dataclass(frozen=True)
class ScalperConfig:
    order_value_rial: int = 2_000_000  # 200,000 toman; paper sizing only
    min_buy_order_value_rial: int = 1_000_000  # 100,000 toman
    min_partial_sell_order_value_rial: int = 5_000_000  # 500,000 toman
    interval_seconds: int = 15 * 60
    max_quote_age_seconds: int = 20 * 60
    cooldown_seconds: int = 45 * 60
    min_samples: int = 5
    pullback_1h_pct: float = 0.60
    min_completed_session_trend_pct: float = 0.10
    max_spread_pct: float = 0.50
    slippage_buffer_pct: float = 0.20  # round-trip allowance, both legs
    max_round_trip_cost_pct: float = 1.00  # no new scalp entries above 1% total friction
    min_net_profit_pct: float = 0.50
    stop_loss_pct: float = 1.50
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


def _round_trip_cost_pct(
    market_class: str,
    spread_pct: float,
    *,
    commission_override_pct: float | None,
    config: ScalperConfig,
) -> float | None:
    commission = commission_override_pct
    if commission is None:
        commission = ROUND_TRIP_FEES_PCT.get(market_class)
    if (
        isinstance(commission, bool)
        or not isinstance(commission, (int, float))
        or not isfinite(float(commission))
        or float(commission) < 0
    ):
        return None
    if (
        not isfinite(spread_pct)
        or spread_pct < 0
        or not isfinite(config.slippage_buffer_pct)
        or config.slippage_buffer_pct < 0
    ):
        return None
    return float(commission) + spread_pct + config.slippage_buffer_pct


def _partial_sell_quantity(
    quantity: int,
    price: float,
    config: ScalperConfig,
) -> tuple[int, str]:
    """Avoid a partial sale below the normal minimum; full liquidation remains allowed."""
    partial = max(1, quantity // 3)
    partial_notional_rial = int(partial * price)
    if partial_notional_rial < config.min_partial_sell_order_value_rial:
        return quantity, "FULL_EXIT_TO_RESPECT_PARTIAL_SELL_MINIMUM"
    return partial, "PARTIAL_EXIT"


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
    round_trip_commission_pct: float | None = None,
    config: ScalperConfig = ScalperConfig(),
) -> ScalperIntent:
    """Return BUY/SELL/WAIT for one instrument; never authorizes execution.

    completed_sessions_trend_pct must be computed from fully completed daily
    sessions only (for example, latest completed close vs close five sessions
    earlier). Quotes from different session_id values are never combined.
    """
    if market_class not in {"equity", "equity_fund", "gold_silver"}:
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
    round_trip_cost_pct = _round_trip_cost_pct(
        market_class,
        latest.spread_pct,
        commission_override_pct=round_trip_commission_pct,
        config=config,
    )
    if round_trip_cost_pct is None:
        return ScalperIntent("WAIT", "COMMISSION_SCHEDULE_UNVERIFIED")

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
            net = gross - round_trip_cost_pct
            if gross <= -config.stop_loss_pct:
                return ScalperIntent(
                    "SELL", "PAPER_STOP_LOSS", quantity=quantity,
                    net_return_pct=round(net, 3),
                )
            if net >= config.min_net_profit_pct:
                exit_quantity, exit_mode = _partial_sell_quantity(
                    quantity, latest.price, config
                )
                return ScalperIntent(
                    "SELL",
                    "COST_AWARE_PARTIAL_PROFIT" if exit_mode == "PARTIAL_EXIT"
                    else "COST_AWARE_FULL_EXIT_FOR_PARTIAL_MINIMUM",
                    quantity=exit_quantity,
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
                quantity=_partial_sell_quantity(
                    quantity, latest.price, config
                )[0],
                net_return_pct=round(
                    _pct(latest.price, average_cost) - round_trip_cost_pct,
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

    # New entries are allowed only when fees + observed spread + slippage
    # consume at most 1% of notional. Existing-position risk exits above this
    # gate still run, so high friction cannot trap an open position.
    if (
        not isfinite(config.max_round_trip_cost_pct)
        or config.max_round_trip_cost_pct <= 0
        or round_trip_cost_pct > config.max_round_trip_cost_pct
    ):
        return ScalperIntent("WAIT", "ROUND_TRIP_FRICTION_TOO_HIGH")

    value = min(config.order_value_rial, max(0, int(cash_rial)))
    value = (value // 10_000) * 10_000
    if value < config.min_buy_order_value_rial:
        return ScalperIntent("WAIT", "BUY_VALUE_BELOW_100K_TOMAN_MINIMUM")
    unit_price = int(latest.price)
    if unit_price <= 0:
        return ScalperIntent("WAIT", "INVALID_ORDER_PRICE")
    order_quantity = value // unit_price
    if order_quantity <= 0:
        return ScalperIntent("WAIT", "ORDER_VALUE_BELOW_ONE_UNIT")
    if order_quantity * unit_price < config.min_buy_order_value_rial:
        return ScalperIntent("WAIT", "ORDER_NOTIONAL_BELOW_100K_TOMAN_MINIMUM")
    return ScalperIntent(
        "BUY", "CURRENT_SESSION_PULLBACK_WITH_COMPLETED_SESSION_TREND",
        value_rial=order_quantity * unit_price,
        quantity=order_quantity,
    )
