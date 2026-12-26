"""Short-horizon, paper-only portfolio scalping signals.

This module deliberately produces intents only. It never submits broker orders.
It uses a trend-filtered pullback/recovery entry and cost-aware partial exits.
All prices and money values are in rial.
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

@dataclass(frozen=True)
class ScalperConfig:
    order_value_rial: int = 2_000_000  # 200,000 toman
    interval_seconds: int = 15 * 60
    max_quote_age_seconds: int = 20 * 60
    cooldown_seconds: int = 45 * 60
    min_samples: int = 17
    pullback_1h_pct: float = 0.60
    min_trend_4h_pct: float = 0.10
    max_trend_drawdown_4h_pct: float = -1.50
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

def evaluate_scalper(
    quotes: Sequence[Quote],
    *,
    now: float,
    market_class: str,
    cash_rial: int,
    quantity: int,
    average_cost: float,
    last_trade_at: float = 0.0,
    entries_today: int = 0,
    config: ScalperConfig = ScalperConfig(),
) -> ScalperIntent:
    """Return BUY/SELL/WAIT for one instrument; never authorizes execution."""
    if market_class not in {"equity", "gold_silver", "agriculture"}:
        return ScalperIntent("WAIT", "ASSET_CLASS_NOT_ENABLED")
    if not isfinite(now) or now <= 0 or not quotes:
        return ScalperIntent("WAIT", "NO_VALID_TIME_OR_QUOTES")
    ordered = sorted(quotes, key=lambda q: q.timestamp)
    if any(not isfinite(q.timestamp) or not isfinite(q.price) or q.price <= 0
           or not isfinite(q.spread_pct) or q.spread_pct < 0 for q in ordered):
        return ScalperIntent("WAIT", "INVALID_QUOTE")
    latest = ordered[-1]
    age = now - latest.timestamp
    if age < 0 or age > config.max_quote_age_seconds:
        return ScalperIntent("WAIT", "STALE_OR_FUTURE_QUOTE")
    if latest.spread_pct > config.max_spread_pct:
        return ScalperIntent("WAIT", "SPREAD_TOO_WIDE")
    # Keep one sample per observation time and require at least one hour of coverage.
    unique = []
    for q in ordered:
        if unique and q.timestamp == unique[-1].timestamp:
            unique[-1] = q
        else:
            unique.append(q)
    if len(unique) < config.min_samples or unique[-1].timestamp - unique[0].timestamp < 4 * 60 * 60:
        return ScalperIntent("WAIT", "INSUFFICIENT_INTRADAY_BASELINE")
    one_hour_ref = min(unique, key=lambda q: abs((latest.timestamp-q.timestamp)-3600))
    four_hour_ref = min(unique, key=lambda q: abs((latest.timestamp-q.timestamp)-14400))
    if latest.timestamp - four_hour_ref.timestamp < 3 * 3600:
        return ScalperIntent("WAIT", "INSUFFICIENT_4H_TREND_HISTORY")
    h1 = _pct(latest.price, one_hour_ref.price)
    h4 = _pct(latest.price, four_hour_ref.price)
    if h1 is None or h4 is None:
        return ScalperIntent("WAIT", "INVALID_REFERENCE_PRICE")

    if quantity > 0 and average_cost > 0:
        gross = _pct(latest.price, average_cost)
        net = gross - config.estimated_round_trip_cost_pct
        if gross <= -config.stop_loss_pct:
            return ScalperIntent("SELL", "PAPER_STOP_LOSS", quantity=quantity, net_return_pct=round(net, 3))
        if net >= config.min_net_profit_pct:
            sell_qty = max(1, quantity // 3)
            return ScalperIntent("SELL", "COST_AWARE_PARTIAL_PROFIT", quantity=sell_qty, net_return_pct=round(net, 3))
        if h1 <= -config.pullback_1h_pct and h4 <= config.max_trend_drawdown_4h_pct:
            return ScalperIntent("SELL", "MOMENTUM_BREAKDOWN", quantity=max(1, quantity // 3), net_return_pct=round(net, 3))

    if last_trade_at and now - last_trade_at < config.cooldown_seconds:
        return ScalperIntent("WAIT", "PER_SYMBOL_COOLDOWN")
    if entries_today >= config.max_daily_entries:
        return ScalperIntent("WAIT", "DAILY_ENTRY_LIMIT")
    # Buy only after a pullback within a non-broken broader trend and a one-sample rebound.
    if len(unique) < 2:
        return ScalperIntent("WAIT", "NO_RECOVERY_CONFIRMATION")
    pullback = h1 <= -config.pullback_1h_pct
    trend_ok = h4 >= config.min_trend_4h_pct and h4 > config.max_trend_drawdown_4h_pct
    recovery = latest.price > unique[-2].price
    if pullback and trend_ok and recovery:
        value = min(config.order_value_rial, max(0, int(cash_rial)))
        value = (value // 10_000) * 10_000
        if value <= 0 or latest.price <= 0:
            return ScalperIntent("WAIT", "INSUFFICIENT_CASH")
        qty = int(value // latest.price)
        if qty <= 0:
            return ScalperIntent("WAIT", "ORDER_VALUE_BELOW_ONE_UNIT")
        return ScalperIntent("BUY", "TREND_PULLBACK_RECOVERY", value_rial=qty * int(latest.price), quantity=qty)
    return ScalperIntent("WAIT", "NO_EDGE_AFTER_TREND_AND_COST_FILTERS")
