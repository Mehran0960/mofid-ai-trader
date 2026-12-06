"""Conservative long-entry signal template; not validated or connected to orders."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence

from .costs import EquityExecutionCosts


@dataclass(frozen=True)
class Candle:
    high: float
    low: float
    close: float
    volume: float
    open: float | None = None


@dataclass(frozen=True)
class Signal:
    action: str
    score: int
    reason: str
    entry_price: float | None = None
    stop_price: float | None = None
    target_price: float | None = None
    expected_net_edge_pct: float | None = None


def _validate(candles: Sequence[Candle]) -> bool:
    return all(
        c.high > 0 and c.low > 0 and c.close > 0 and c.volume >= 0
        and c.high >= c.low
        and c.low <= c.close <= c.high
        for c in candles
    )


def ema_series(values: Sequence[float], period: int) -> list[float]:
    if period < 2 or len(values) < period:
        raise ValueError("not enough values for EMA")
    alpha = 2.0 / (period + 1.0)
    current = sum(values[:period]) / period
    result = [current]
    for value in values[period:]:
        current = alpha * value + (1.0 - alpha) * current
        result.append(current)
    return result


def rsi(values: Sequence[float], period: int = 14) -> float:
    if period < 2 or len(values) <= period:
        raise ValueError("not enough values for RSI")
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((period - 1) * avg_gain + gain) / period
        avg_loss = ((period - 1) * avg_loss + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))


def atr(candles: Sequence[Candle], period: int = 14) -> float:
    if period < 2 or len(candles) <= period:
        raise ValueError("not enough candles for ATR")
    true_ranges = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous_close = candles[index - 1].close
        true_ranges.append(max(
            current.high - current.low,
            abs(current.high - previous_close),
            abs(current.low - previous_close),
        ))
    value = sum(true_ranges[:period]) / period
    for true_range in true_ranges[period:]:
        value = ((period - 1) * value + true_range) / period
    return value


def analyze_long_entry(
    candles: Sequence[Candle],
    *,
    costs: EquityExecutionCosts = EquityExecutionCosts(),
    min_net_edge_pct: float = 0.005,
) -> Signal:
    """Return a candidate signal only when all filters align.

    Requires at least 60 ordered candles. The thresholds are experimental and
    must pass out-of-sample backtesting and paper trading before use.
    """
    if not isfinite(min_net_edge_pct) or min_net_edge_pct < 0:
        return Signal("WAIT", 0, "INVALID_COST_EDGE_THRESHOLD")
    if len(candles) < 60:
        return Signal("WAIT", 0, "INSUFFICIENT_HISTORY")
    if not _validate(candles):
        return Signal("WAIT", 0, "INVALID_CANDLE_DATA")

    closes = [c.close for c in candles]
    volumes = [c.volume for c in candles]
    fast = ema_series(closes, 9)
    medium = ema_series(closes, 21)
    slow = ema_series(closes, 50)
    current_rsi = rsi(closes, 14)
    current_atr = atr(candles, 14)
    total_volume = sum(volumes[-20:])
    vwap = (
        sum(((c.high + c.low + c.close) / 3.0) * c.volume for c in candles[-20:])
        / total_volume
        if total_volume > 0 else 0.0
    )
    prior_avg_volume = sum(volumes[-21:-1]) / 20.0
    relative_volume = volumes[-1] / prior_avg_volume if prior_avg_volume > 0 else 0.0

    checks = {
        "EMA_TREND": fast[-1] > medium[-1] > slow[-1],
        "EMA_MOMENTUM": medium[-1] > medium[-3],
        "ABOVE_VWAP": vwap > 0 and closes[-1] > vwap,
        "RSI_RANGE": 52.0 <= current_rsi <= 68.0,
        "RELATIVE_VOLUME": relative_volume >= 1.2,
        "ATR_VALID": current_atr > 0,
    }
    failed = [name for name, passed in checks.items() if not passed]
    score = round(100 * sum(checks.values()) / len(checks))
    if failed:
        return Signal(
            "WAIT",
            score,
            "FILTERS_NOT_ALIGNED:" + ",".join(failed),
        )

    entry = closes[-1]
    stop = entry - 1.5 * current_atr
    target = entry + 2.5 * current_atr
    if stop <= 0 or target <= entry:
        return Signal("WAIT", score, "INVALID_RISK_LEVELS")

    try:
        effective_entry = costs.effective_buy_price(entry) * (1.0 + costs.buy_fee_rate)
        effective_target = costs.effective_sell_price(target) * (1.0 - costs.sell_fee_rate)
        net_target_edge = (effective_target / effective_entry) - 1.0
    except (ValueError, ZeroDivisionError):
        return Signal("WAIT", score, "INVALID_EXECUTION_COSTS")
    if not isfinite(net_target_edge) or net_target_edge < min_net_edge_pct:
        return Signal("WAIT", score, "NET_EDGE_BELOW_COST_THRESHOLD")

    # A relative conviction score ranks already-qualified opportunities; it is
    # not a calibrated probability of profit. The six hard filters above remain
    # mandatory, while these continuous features break ties between candidates.
    trend_strength = max(0.0, (fast[-1] - slow[-1]) / current_atr)
    momentum_strength = max(0.0, (medium[-1] - medium[-3]) / current_atr)
    trend_score = min(100.0, 50.0 + 25.0 * trend_strength)
    momentum_score = min(100.0, 50.0 + 150.0 * momentum_strength)
    volume_score = min(100.0, 50.0 + 25.0 * (relative_volume - 1.0))
    rsi_score = max(60.0, 100.0 - 5.0 * abs(current_rsi - 60.0))
    edge_score = min(
        100.0,
        50.0 + 50.0 * net_target_edge / max(min_net_edge_pct, 0.005),
    )
    score = round(
        0.25 * trend_score
        + 0.20 * momentum_score
        + 0.20 * volume_score
        + 0.15 * rsi_score
        + 0.20 * edge_score
    )

    return Signal(
        "BUY_CANDIDATE",
        score,
        "ALL_EXPERIMENTAL_FILTERS_ALIGNED",
        entry_price=entry,
        stop_price=stop,
        target_price=target,
        expected_net_edge_pct=net_target_edge * 100.0,
    )
