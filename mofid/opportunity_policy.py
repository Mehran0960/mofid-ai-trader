"""Conservative shortlist policy for the best eligible Mofid opportunities.

The shortlist is a ranking aid, not a probability forecast or broker order.
It deliberately returns zero to three items; three is never a quota.
"""
from __future__ import annotations

from math import isfinite
from typing import Mapping, Sequence

MAX_SHORTLIST_SIZE = 3
MIN_RISK_REWARD_RATIO = 1.25
MIN_HISTORY_BARS = 120
ALLOWED_REGIMES = frozenset({"BULL", "NEUTRAL"})


def _finite_number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def select_top_opportunities(
    candidates: Sequence[Mapping[str, object]],
    *,
    limit: int = MAX_SHORTLIST_SIZE,
) -> list[dict]:
    """Return up to three strong Paper-eligible candidates in risk-adjusted order."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= MAX_SHORTLIST_SIZE:
        raise ValueError("limit must be an integer between 0 and 3")
    qualified: list[tuple[tuple[float, float, float, str], dict]] = []

    for source in candidates:
        if not isinstance(source, Mapping) or source.get("paper_eligible") is not True:
            continue
        if str(source.get("market_regime") or "").upper() not in ALLOWED_REGIMES:
            continue
        bars = _finite_number(source.get("history_bars"))
        score = _finite_number(source.get("signal_score"))
        edge = _finite_number(source.get("target_net_pct"))
        entry_min = _finite_number(source.get("entry_min"))
        entry_max = _finite_number(source.get("entry_max"))
        stop = _finite_number(source.get("stop_reference"))
        target = _finite_number(source.get("target_reference"))
        symbol = str(source.get("symbol") or "").strip()
        if (
            not symbol or bars is None or bars < MIN_HISTORY_BARS
            or score is None or not 0 <= score <= 100
            or edge is None or edge <= 0
            or entry_min is None or entry_max is None or entry_min <= 0
            or entry_max < entry_min
            or stop is None or stop <= 0 or stop >= entry_max
            or target is None or target <= entry_max
        ):
            continue
        risk = entry_max - stop
        reward = target - entry_max
        if risk <= 0:
            continue
        risk_reward = reward / risk
        if not isfinite(risk_reward) or risk_reward < MIN_RISK_REWARD_RATIO:
            continue
        item = dict(source)
        item["risk_reward_ratio"] = round(risk_reward, 3)
        item["execution_state"] = "PAPER_REVALIDATION_ONLY"
        item["live_execution_allowed"] = False
        item["order_authorized"] = False
        item["shortlist_note"] = "Top-ranked eligible setup; requires fresh next-session and account checks"
        ranking_score = edge * min(risk_reward, 5.0)
        key = (ranking_score, edge, score, symbol)
        qualified.append((key, item))

    qualified.sort(key=lambda pair: (-pair[0][0], -pair[0][1], -pair[0][2], pair[0][3]))
    result: list[dict] = []
    for rank, (_, item) in enumerate(qualified[:limit], 1):
        item["opportunity_rank"] = rank
        item["ranking_score"] = round(
            float(item["target_net_pct"]) * min(float(item["risk_reward_ratio"]), 5.0), 4
        )
        result.append(item)
    return result
