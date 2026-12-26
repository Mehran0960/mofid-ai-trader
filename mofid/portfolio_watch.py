"""Build an exact, private in-memory watch universe from reconciled holdings."""
from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from .market_sessions import classify_instrument


_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _positive_quantity(value: object) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        number = float(value)
        return math.isfinite(number) and number > 0
    text = unicodedata.normalize("NFKC", str(value)).translate(_DIGITS)
    text = text.replace(",", "").replace("٬", "").replace(" ", "")
    try:
        number = float(text)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def build_portfolio_watch_universe(
    performance_rows: object,
    catalogue: Sequence[Mapping[str, object]],
    *,
    crosscheck_status: str,
) -> dict[str, Any]:
    """Resolve each positive holding to one exact active broker ISIN.

    The caller must pass a successful API-vs-visible-portfolio quantity
    cross-check. Holdings values are only used in memory to decide which ISINs
    are held; this module never returns quantities, balances or cost basis.
    """
    if crosscheck_status != "PORTFOLIO_QUANTITIES_MATCHED":
        return {"status": "BLOCKED_PORTFOLIO_CROSSCHECK", "symbols": [], "holding_count": 0}
    if not isinstance(performance_rows, list) or not performance_rows:
        return {"status": "BLOCKED_PORTFOLIO_UNAVAILABLE", "symbols": [], "holding_count": 0}

    by_isin: dict[str, Mapping[str, object]] = {}
    duplicate_catalogue_isins: set[str] = set()
    for item in catalogue:
        if not isinstance(item, Mapping):
            continue
        isin = str(item.get("isin") or "").strip().upper()
        if not isin or item.get("is_active") is not True:
            continue
        if isin in by_isin:
            duplicate_catalogue_isins.add(isin)
        else:
            by_isin[isin] = item
    if duplicate_catalogue_isins:
        return {"status": "BLOCKED_DUPLICATE_CATALOGUE_ISIN", "symbols": [], "holding_count": 0}

    resolved: dict[str, dict[str, str]] = {}
    for holding in performance_rows:
        if not isinstance(holding, Mapping):
            return {"status": "BLOCKED_HOLDING_SCHEMA", "symbols": [], "holding_count": 0}
        if not _positive_quantity(holding.get("asset")):
            continue
        isin = str(holding.get("symbolIsin") or "").strip().upper()
        if not isin:
            return {"status": "BLOCKED_HOLDING_ISIN_MISSING", "symbols": [], "holding_count": 0}
        instrument = by_isin.get(isin)
        if instrument is None:
            return {"status": "BLOCKED_ACTIVE_CATALOGUE_MATCH_MISSING", "symbols": [], "holding_count": 0}
        catalogue_name = str(instrument.get("name") or "").strip()
        holding_name = str(holding.get("symbolName") or "").strip()
        if not catalogue_name or not holding_name:
            return {"status": "BLOCKED_SYMBOL_NAME_MISSING", "symbols": [], "holding_count": 0}
        if isin in resolved:
            return {"status": "BLOCKED_DUPLICATE_HOLDING_ISIN", "symbols": [], "holding_count": 0}
        resolved[isin] = {
            "isin": isin,
            "name": catalogue_name,
            "market_class": str(
                instrument.get("market_class")
                or classify_instrument(catalogue_name, str(instrument.get("market_metadata") or ""))
            ),
        }

    symbols = [resolved[key] for key in sorted(resolved)]
    return {
        "status": "PORTFOLIO_WATCH_READY" if symbols else "NO_POSITIVE_HOLDINGS",
        "symbols": symbols,
        "holding_count": len(symbols),
    }
