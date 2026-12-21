"""Read-only schema inspection for the authenticated EasyTrader portfolio API.

Only JSON field paths and value types are retained. Portfolio values, symbol
names, identifiers, quantities and cash amounts are deliberately discarded.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any


SEMANTIC_KEYS = {
    "isin": {"symbolisin", "isin", "customerisin"},
    "symbol": {"symbolname", "symbol", "ticker", "title", "name"},
    "quantity": {
        "asset", "quantity", "volume", "stock", "count",
        "availablequantity", "remainasset", "remainingquantity",
    },
    "cost_basis": {
        "buyaverageprice", "averageprice", "costprice",
        "purchaseprice", "avgprice",
    },
    "market_value": {
        "marketvalue", "currentvalue", "stockvalue",
        "totalvalue", "assetvalue",
    },
}


def _value_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, list):
        return "array"
    return "other"


def _collect_shape(
    value: object,
    *,
    prefix: str,
    field_types: dict[str, set[str]],
    depth: int = 0,
) -> None:
    if depth > 4:
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            if not isinstance(key, str) or not key or len(key) > 100:
                continue
            path = f"{prefix}.{key}" if prefix else key
            field_types[path].add(_value_type(child))
            if isinstance(child, Mapping):
                _collect_shape(
                    child, prefix=path, field_types=field_types, depth=depth + 1
                )
            elif isinstance(child, list):
                for item in child[:5]:
                    if isinstance(item, Mapping):
                        _collect_shape(
                            item, prefix=path + "[]",
                            field_types=field_types, depth=depth + 1,
                        )


def summarise_portfolio_performance(payload: object) -> dict[str, Any]:
    """Summarise the portfolio API schema without retaining private values."""
    if not isinstance(payload, Mapping):
        return {
            "status": "PORTFOLIO_PERFORMANCE_SCHEMA_INVALID",
            "item_count": 0,
            "field_paths": [],
            "field_types": {},
            "semantic_matches": {key: [] for key in SEMANTIC_KEYS},
        }
    rows = payload.get("items")
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        return {
            "status": "PORTFOLIO_PERFORMANCE_SCHEMA_INVALID",
            "item_count": 0,
            "field_paths": [],
            "field_types": {},
            "semantic_matches": {key: [] for key in SEMANTIC_KEYS},
        }

    field_types: dict[str, set[str]] = defaultdict(set)
    for row in rows[:100]:
        _collect_shape(row, prefix="items[]", field_types=field_types)

    paths = sorted(field_types)[:160]
    semantic_matches: dict[str, list[str]] = {}
    for semantic, names in SEMANTIC_KEYS.items():
        semantic_matches[semantic] = [
            path for path in paths
            if path.rsplit(".", 1)[-1].replace("[]", "").casefold() in names
        ]

    return {
        "status": "PORTFOLIO_PERFORMANCE_READY",
        "item_count": len(rows),
        "field_paths": paths,
        "field_types": {
            path: sorted(field_types[path]) for path in paths
        },
        "semantic_matches": semantic_matches,
    }
