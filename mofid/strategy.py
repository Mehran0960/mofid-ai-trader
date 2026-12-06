"""Experimental long-only strategies for historical and paper research.

Signal scores are relative ranking features, not calibrated win probabilities.
Every candidate is still subject to execution-cost, price-gap, and portfolio
risk gates in the backtest. Nothing in this module places broker orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence

from .costs import EquityExecutionCosts


STRATEGY_NAMES = (
    "trend_confluence",
    "breakout_20",
    "trend_pullback",
    "momentum_20",
    "mean_reversion",
)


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
        and (c.open is None or (
            isfinite(c.open) and c.open > 0 and c.low <= c.open <= c.high
        ))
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


def _score(
    *,
    trend_strength: float,
    momentum_strength: float,
    relative_volume: float,
    current_rsi: float,
    net_target_edge: float,
    min_net_edge_pct: float,
) -> int:
    trend_score = min(100.0, max(0.0, 50.0 + 25.0 * trend_strength))
    momentum_score = min(100.0, max(0.0, 50.0 + 100.0 * momentum_strength))
    volume_score = min(100.0, max(0.0, 50.0 + 25.0 * (relative_volume - 1.0)))
    rsi_score = max(0.0, 100.0 - 4.0 * abs(current_rsi - 60.0))
    edge_score = min(
        100.0,
        max(0.0, 50.0 + 50.0 * net_target_edge / max(min_net_edge_pct, 0.005)),
    )
    return round(
        0.25 * trend_score
        + 0.20 * momentum_score
        + 0.15 * volume_score
        + 0.15 * rsi_score
        + 0.25 * edge_score
    )


def _candidate(
    *,
    entry: float,
    current_atr: float,
    stop_atr: float,
    target_atr: float,
    costs: EquityExecutionCosts,
    min_net_edge_pct: float,
    score: int,
    reason: str,
) -> Signal:
    stop = entry - stop_atr * current_atr
    target = entry + target_atr * current_atr
    if stop <= 0 or target <= entry:
        return Signal("WAIT", score, "INVALID_RISK_LEVELS")
    try:
        effective_entry = costs.effective_buy_price(entry) * (1.0 + costs.buy_fee_rate)
        effective_target = costs.effective_sell_price(target) * (1.0 - costs.sell_fee_rate)
        net_target_edge = effective_target / effective_entry - 1.0
    except (ValueError, ZeroDivisionError):
        return Signal("WAIT", score, "INVALID_EXECUTION_COSTS")
    if not isfinite(net_target_edge) or net_target_edge < min_net_edge_pct:
        return Signal("WAIT", score, "NET_EDGE_BELOW_COST_THRESHOLD")
    target_score = min(100.0, max(0.0, 50.0 + 10.0 * net_target_edge * 100.0))
    ranked_score = round(0.85 * score + 0.15 * target_score)
    return Signal(
        "BUY_CANDIDATE",
        ranked_score,
        reason,
        entry_price=entry,
        stop_price=stop,
        target_price=target,
        # This is the net return if the target fills, not an expected value
        # and not a probability of success.
        expected_net_edge_pct=net_target_edge * 100.0,
    )


def analyze_long_entry(
    candles: Sequence[Candle],
    *,
    costs: EquityExecutionCosts = EquityExecutionCosts(),
    min_net_edge_pct: float = 0.005,
    strategy_name: str = "trend_confluence",
) -> Signal:
    """Evaluate one fixed experimental strategy on completed candles.

    Requires at least 120 ordered candles to keep indicator history consistent
    across the strategy families. The default keeps the original signal logic
    for comparison; alternative strategies must beat it out of sample.
    """
    if strategy_name not in STRATEGY_NAMES:
        return Signal("WAIT", 0, "UNKNOWN_STRATEGY")
    if not isfinite(min_net_edge_pct) or min_net_edge_pct < 0:
        return Signal("WAIT", 0, "INVALID_COST_EDGE_THRESHOLD")
    if not _validate(candles):
        return Signal("WAIT", 0, "INVALID_CANDLE_DATA")
    if len(candles) < 120:
        return Signal("WAIT", 0, "INSUFFICIENT_HISTORY")

    closes = [c.close for c in candles]
    volumes = [c.volume for c in candles]
    fast = ema_series(closes, 9)
    ema10 = ema_series(closes, 10)
    ema20 = ema_series(closes, 20)
    ema21 = ema_series(closes, 21)
    ema50 = ema_series(closes, 50)
    ema100 = ema_series(closes, 100)
    current_rsi = rsi(closes, 14)
    current_atr = atr(candles, 14)
    if current_atr <= 0:
        return Signal("WAIT", 0, "ATR_INVALID")
    prior_avg_volume = sum(volumes[-21:-1]) / 20.0
    relative_volume = volumes[-1] / prior_avg_volume if prior_avg_volume > 0 else 0.0
    entry = closes[-1]

    # Indicators are based only on the supplied completed-candle history.
    # The breakout high excludes the current candle to avoid look-ahead bias.
    prior_high_20 = max(c.high for c in candles[-21:-1])
    roc20 = entry / closes[-21] - 1.0
    trend_strength = (ema20[-1] - ema100[-1]) / current_atr
    momentum_strength = (ema20[-1] - ema20[-6]) / current_atr

    if strategy_name == "trend_confluence":
        total_volume = sum(volumes[-20:])
        rolling_vwap = (
            sum(
                ((c.high + c.low + c.close) / 3.0) * c.volume
                for c in candles[-20:]
            ) / total_volume
            if total_volume > 0 else 0.0
        )
        checks = {
            "EMA_TREND": fast[-1] > ema21[-1] > ema50[-1],
            "EMA_MOMENTUM": ema21[-1] > ema21[-3],
            "ABOVE_VWAP": rolling_vwap > 0 and entry > rolling_vwap,
            "RSI_RANGE": 52.0 <= current_rsi <= 68.0,
            "RELATIVE_VOLUME": relative_volume >= 1.2,
        }
        if not all(checks.values()):
            failed = ",".join(name for name, passed in checks.items() if not passed)
            return Signal("WAIT", round(100 * sum(checks.values()) / len(checks)), "FILTERS_NOT_ALIGNED:" + failed)
        score = _score(
            trend_strength=trend_strength,
            momentum_strength=momentum_strength,
            relative_volume=relative_volume,
            current_rsi=current_rsi,
            net_target_edge=0.0,
            min_net_edge_pct=min_net_edge_pct,
        )
        return _candidate(
            entry=entry, current_atr=current_atr, stop_atr=1.5, target_atr=2.5,
            costs=costs, min_net_edge_pct=min_net_edge_pct, score=score,
            reason="TREND_CONFLUENCE",
        )

    if strategy_name == "breakout_20":
        checks = {
            "PRIOR_20_BAR_BREAKOUT": entry > prior_high_20,
            "EMA_TREND": ema20[-1] > ema50[-1] > ema100[-1],
            "EMA50_RISING": ema50[-1] > ema50[-6],
            "RSI_RANGE": 52.0 <= current_rsi <= 78.0,
            "RELATIVE_VOLUME": relative_volume >= 1.05,
        }
        if not all(checks.values()):
            failed = ",".join(name for name, passed in checks.items() if not passed)
            return Signal("WAIT", round(100 * sum(checks.values()) / len(checks)), "FILTERS_NOT_ALIGNED:" + failed)
        score = _score(
            trend_strength=trend_strength,
            momentum_strength=momentum_strength,
            relative_volume=relative_volume,
            current_rsi=current_rsi,
            net_target_edge=0.0,
            min_net_edge_pct=min_net_edge_pct,
        )
        return _candidate(
            entry=entry, current_atr=current_atr, stop_atr=2.0, target_atr=4.2,
            costs=costs, min_net_edge_pct=min_net_edge_pct, score=score,
            reason="BREAKOUT_20",
        )

    if strategy_name == "trend_pullback":
        previous_close = closes[-2]
        crossed_fast = previous_close <= ema10[-2] and entry > ema10[-1]
        near_ema20 = abs(entry - ema20[-1]) <= 0.55 * current_atr and entry > ema10[-1]
        checks = {
            "LONG_TREND": ema20[-1] > ema50[-1] > ema100[-1],
            "EMA50_RISING": ema50[-1] > ema50[-6],
            "PULLBACK_RECOVERY": crossed_fast or near_ema20,
            "RSI_RANGE": 45.0 <= current_rsi <= 67.0,
            "RELATIVE_VOLUME": relative_volume >= 0.80,
        }
        if not all(checks.values()):
            failed = ",".join(name for name, passed in checks.items() if not passed)
            return Signal("WAIT", round(100 * sum(checks.values()) / len(checks)), "FILTERS_NOT_ALIGNED:" + failed)
        score = _score(
            trend_strength=trend_strength,
            momentum_strength=momentum_strength,
            relative_volume=relative_volume,
            current_rsi=current_rsi,
            net_target_edge=0.0,
            min_net_edge_pct=min_net_edge_pct,
        )
        return _candidate(
            entry=entry, current_atr=current_atr, stop_atr=1.8, target_atr=3.6,
            costs=costs, min_net_edge_pct=min_net_edge_pct, score=score,
            reason="TREND_PULLBACK",
        )

    if strategy_name == "momentum_20":
        checks = {
            "LONG_TREND": ema20[-1] > ema50[-1] > ema100[-1],
            "PRICE_ABOVE_EMA20": entry > ema20[-1],
            "POSITIVE_ROC20": roc20 >= 0.02,
            "RSI_RANGE": 50.0 <= current_rsi <= 78.0,
            "RELATIVE_VOLUME": relative_volume >= 0.85,
        }
        if not all(checks.values()):
            failed = ",".join(name for name, passed in checks.items() if not passed)
            return Signal("WAIT", round(100 * sum(checks.values()) / len(checks)), "FILTERS_NOT_ALIGNED:" + failed)
        score = _score(
            trend_strength=trend_strength,
            momentum_strength=momentum_strength,
            relative_volume=relative_volume,
            current_rsi=current_rsi,
            net_target_edge=0.0,
            min_net_edge_pct=min_net_edge_pct,
        )
        return _candidate(
            entry=entry, current_atr=current_atr, stop_atr=2.2, target_atr=5.0,
            costs=costs, min_net_edge_pct=min_net_edge_pct, score=score,
            reason="MOMENTUM_20",
        )

    # Mean reversion is deliberately conditional on a longer-term rising trend.
    # It buys a recovery through EMA10 after a weak/oversold short-term move.
    previous_ema10 = ema10[-2]
    prior_rsi = rsi(closes[:-1], 14)
    checks = {
        "LONG_TREND": ema50[-1] > ema100[-1] and ema100[-1] > ema100[-6],
        "ABOVE_EMA100": entry > ema100[-1],
        "OVERSOLD_RECOVERY": prior_rsi <= 42.0 and entry > ema10[-1] and closes[-2] <= previous_ema10,
        "RELATIVE_VOLUME": relative_volume >= 0.80,
    }
    if not all(checks.values()):
        failed = ",".join(name for name, passed in checks.items() if not passed)
        return Signal("WAIT", round(100 * sum(checks.values()) / len(checks)), "FILTERS_NOT_ALIGNED:" + failed)
    score = _score(
        trend_strength=trend_strength,
        momentum_strength=momentum_strength,
        relative_volume=relative_volume,
        current_rsi=current_rsi,
        net_target_edge=0.0,
        min_net_edge_pct=min_net_edge_pct,
    )
    return _candidate(
        entry=entry, current_atr=current_atr, stop_atr=1.5, target_atr=2.5,
        costs=costs, min_net_edge_pct=min_net_edge_pct, score=score,
        reason="MEAN_REVERSION",
    )
