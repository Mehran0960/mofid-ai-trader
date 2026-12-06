"""Market-wide breadth regime classifier for Tehran listed equities."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Mapping


@dataclass(frozen=True)
class MarketRegime:
    label: str
    advance_ratio: float | None
    index_positive: bool | None
    equal_weighted_positive: bool | None
    reason: str


def _optional_float(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def classify_market_context(context: Mapping[str, object] | None) -> MarketRegime:
    """Classify a snapshot using full-market breadth and, when fresh, both indices.

    Thresholds are deliberately broad and are research parameters. Missing or
    malformed context is UNKNOWN rather than silently treated as bullish.
    """
    if not isinstance(context, Mapping):
        return MarketRegime("UNKNOWN", None, None, None, "MISSING_CONTEXT")

    ratio = _optional_float(context.get("advance_ratio"))
    valid_rows = _optional_float(context.get("valid_rows"))
    if ratio is None or not 0 <= ratio <= 1 or valid_rows is None or valid_rows < 25:
        return MarketRegime("UNKNOWN", ratio, None, None, "INVALID_BREADTH")
    breadth_counts = [
        _optional_float(context.get("advancers")),
        _optional_float(context.get("decliners")),
        _optional_float(context.get("unchanged")),
    ]
    if all(value is not None for value in breadth_counts):
        advancers, decliners, unchanged = (float(value) for value in breadth_counts)
        count_total = advancers + decliners + unchanged
        if count_total < 25:
            return MarketRegime("UNKNOWN", ratio, None, None, "INSUFFICIENT_BREADTH_DENOMINATOR")
        mover_total = advancers + decliners
        if mover_total < 25:
            return MarketRegime("UNKNOWN", None, None, None, "INSUFFICIENT_MOVING_SYMBOLS")
        # Exclude unchanged instruments from the directional ratio. A flat
        # market must never become bearish simply because advancers are zero.
        ratio = advancers / mover_total

    index_change = _optional_float(context.get("index_change"))
    equal_change = _optional_float(context.get("equal_weighted_index_change"))
    index_positive = index_change > 0 if index_change is not None else None
    equal_positive = equal_change > 0 if equal_change is not None else None
    overview_fresh = str(context.get("market_overview_fresh", "0")) in ("1", "True", "true")

    if ratio <= 0.30:
        return MarketRegime("BEAR", ratio, index_positive, equal_positive, "VERY_WEAK_BREADTH")
    if ratio >= 0.70:
        return MarketRegime("BULL", ratio, index_positive, equal_positive, "VERY_STRONG_BREADTH")

    if overview_fresh and index_positive is False and equal_positive is False and ratio <= 0.42:
        return MarketRegime("BEAR", ratio, index_positive, equal_positive, "BOTH_INDICES_DOWN_AND_WEAK_BREADTH")
    if overview_fresh and index_positive is True and equal_positive is True and ratio >= 0.58:
        return MarketRegime("BULL", ratio, index_positive, equal_positive, "BOTH_INDICES_UP_AND_STRONG_BREADTH")

    return MarketRegime("NEUTRAL", ratio, index_positive, equal_positive, "MIXED_MARKET_BREADTH")
