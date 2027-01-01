"""Conservative signal qualification from native Mofid quotes.

This path is independent of TSETMC. It uses only broker-authenticated price,
turnover and top-of-book observations. A qualified row is a research/watchlist
signal, not permission to submit an order; account, lot, price-band, fee and
broker-order reconciliation gates remain separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Mapping, Sequence


@dataclass(frozen=True)
class NativeSignalPolicy:
    min_universe: int = 20
    min_positive_breadth: float = 0.60
    min_samples: int = 6
    min_score: float = 65.0
    min_change_1h_pct: float = 0.50
    min_change_2h_pct: float = 1.00
    min_change_day_pct: float = 1.00
    min_turnover_1h_change_rial: float = 500_000_000.0
    max_spread_pct: float = 1.0
    max_quote_age_seconds: int = 240


DEFAULT_NATIVE_POLICIES: dict[str, NativeSignalPolicy] = {
    "equity": NativeSignalPolicy(min_universe=20),
    "fixed_income": NativeSignalPolicy(min_universe=12),
    "extended_fund": NativeSignalPolicy(min_universe=8),
    "gold_silver": NativeSignalPolicy(min_universe=8),
    "agriculture": NativeSignalPolicy(min_universe=6),
    "energy_instruments": NativeSignalPolicy(min_universe=6),
    "energy_physical": NativeSignalPolicy(min_universe=6),
}


def _finite(row: Mapping[str, object], key: str) -> float | None:
    try:
        value = float(row.get(key))
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) else None


def qualify_native_quote_candidates(
    ranked_rows: Sequence[Mapping[str, object]],
    *,
    market_class: str,
    policy: NativeSignalPolicy | None = None,
) -> dict:
    """Require independent trend, turnover, spread and market-breadth evidence.

    No TSETMC code, client-type flow or TSETMC event timestamp is required.
    Fresh Mofid quotes must still cover a minimum cross-section of the same
    asset class. The returned status never authorizes or submits an order.
    """
    rules = policy or DEFAULT_NATIVE_POLICIES.get(market_class, NativeSignalPolicy())
    unique: dict[str, Mapping[str, object]] = {}
    for row in ranked_rows:
        isin = str(row.get("isin") or "").strip()
        quote_age = _finite(row, "quote_age_seconds")
        try:
            sample_count = int(row.get("sample_count") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        offline_reference = row.get("offline_reference_eligible") is True
        trade_date = row.get("market_trade_date")
        try:
            trade_date_valid = isinstance(trade_date, int) and not isinstance(trade_date, bool) and trade_date >= 20100101
        except (TypeError, ValueError, OverflowError):
            trade_date_valid = False
        if (
            not isin
            or str(row.get("market_class") or "") != market_class
            or sample_count < rules.min_samples
            or quote_age is None
            or quote_age < 0
            or (not offline_reference and quote_age > rules.max_quote_age_seconds)
            or (offline_reference and not trade_date_valid)
            or _finite(row, "change_1h_pct") is None
        ):
            continue
        unique[isin] = row
    universe = list(unique.values())
    breadth_count = len(universe)
    positive_count = sum(
        1 for row in universe
        if float(row["change_1h_pct"]) > 0
        and (_finite(row, "change_day_pct") or 0.0) > 0
    )
    breadth = positive_count / breadth_count if breadth_count else 0.0

    diagnostics = {
        "market_class": market_class,
        "universe_count": breadth_count,
        "positive_count": positive_count,
        "positive_breadth": round(breadth, 4),
        "status": "BLOCKED_INSUFFICIENT_NATIVE_UNIVERSE",
        "candidates": [],
        "execution_authorized": False,
        "source": "MOFID_NATIVE_QUOTES_NO_TSETMC",
    }
    if breadth_count < rules.min_universe:
        return diagnostics
    if breadth < rules.min_positive_breadth:
        diagnostics["status"] = "BLOCKED_WEAK_NATIVE_MARKET_BREADTH"
        return diagnostics

    candidates: list[dict] = []
    for row in universe:
        score = _finite(row, "priority_score")
        change_1h = _finite(row, "change_1h_pct")
        change_2h = _finite(row, "change_2h_pct")
        change_day = _finite(row, "change_day_pct")
        turnover_change = _finite(row, "turnover_1h_change_rial")
        spread = _finite(row, "spread_pct")
        offline_reference = row.get("offline_reference_eligible") is True
        spread_invalid = (
            (spread is None and not offline_reference)
            or (spread is not None and (spread < 0 or spread > rules.max_spread_pct))
        )
        if (
            row.get("watch_state") != "SHORT_TERM_WATCH"
            or score is None or score < rules.min_score
            or change_1h is None or change_1h < rules.min_change_1h_pct
            or change_2h is None or change_2h < rules.min_change_2h_pct
            or change_day is None or change_day < rules.min_change_day_pct
            or turnover_change is None
            or turnover_change < rules.min_turnover_1h_change_rial
            or spread_invalid
        ):
            continue
        isin = str(row.get("isin") or "").strip()
        symbol = str(row.get("symbol") or "").strip()
        if not isin or not symbol:
            continue
        candidates.append({
            "isin": isin,
            "symbol": symbol,
            "market_class": market_class,
            "priority_score": round(score, 1),
            "change_1h_pct": round(change_1h, 3),
            "change_2h_pct": round(change_2h, 3),
            "change_day_pct": round(change_day, 3),
            "turnover_1h_change_rial": round(turnover_change),
            "spread_pct": round(spread, 3) if spread is not None else None,
            "sample_count": int(row.get("sample_count") or 0),
            "quote_age_seconds": int(row.get("quote_age_seconds") or 0),
            "market_trade_date": row.get("market_trade_date"),
            "offline_reference_eligible": offline_reference,
            "source": "MOFID_NATIVE_QUOTES_NO_TSETMC",
            "execution_authorized": False,
        })
    candidates.sort(key=lambda item: (-item["priority_score"], -item["change_1h_pct"], item["symbol"]))
    diagnostics["candidates"] = candidates[:3]
    diagnostics["status"] = "NATIVE_EVIDENCE_READY" if candidates else "NO_NATIVE_CANDIDATE_PASSED"
    return diagnostics
