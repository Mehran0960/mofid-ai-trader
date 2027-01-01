"""Read-only schema inspection for the authenticated EasyTrader portfolio API.

Only JSON field paths and value types are retained. Portfolio values, symbol
names, identifiers, quantities and cash amounts are deliberately discarded.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
import math
import re
import unicodedata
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



_PERSIAN_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _normalise_text(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).translate(_PERSIAN_DIGITS)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    text = re.sub(r"[\u064b-\u065f\u0670]", "", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _quantity(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number) and number >= 0 and number.is_integer():
            return int(number)
        return None
    text = _normalise_text(value)
    digits = re.sub(r"[^0-9]", "", text)
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def summarise_portfolio_holdings_against_catalogue(
    holdings: object,
    catalogue_rows: object,
) -> dict[str, Any]:
    """Summarise held ISIN mapping and minimum-order eligibility without values."""
    from .market_sessions import classify_instrument
    from .auto_order_broker_snapshot import minimum_notional_for_instrument

    if not isinstance(holdings, Mapping):
        raise ValueError("PORTFOLIO_HOLDINGS_SCHEMA_INVALID")
    if not isinstance(catalogue_rows, list):
        raise ValueError("PORTFOLIO_CATALOGUE_SCHEMA_INVALID")

    by_isin: dict[str, Mapping[str, Any]] = {}
    for row in catalogue_rows:
        if not isinstance(row, Mapping):
            raise ValueError("PORTFOLIO_CATALOGUE_ROW_INVALID")
        isin = str(row.get("symbolIsin") or "").strip().upper()
        if len(isin) != 12:
            continue
        if isin in by_isin:
            raise ValueError("PORTFOLIO_CATALOGUE_ISIN_DUPLICATE")
        by_isin[isin] = row

    class_counts: dict[str, int] = defaultdict(int)
    minimum_counts: dict[str, int] = defaultdict(int)
    mapped = unclassified = under_100k = 0

    for raw_isin, quantity in holdings.items():
        isin = str(raw_isin or "").strip().upper()
        numeric_quantity = _quantity(quantity)
        if len(isin) != 12 or numeric_quantity is None or numeric_quantity <= 0:
            raise ValueError("PORTFOLIO_HOLDING_IDENTITY_OR_QUANTITY_INVALID")
        row = by_isin.get(isin)
        if row is None:
            unclassified += 1
            continue
        name = str(row.get("symbolName") or row.get("symbolTitle") or "").strip()
        if not name:
            unclassified += 1
            continue
        metadata = " ".join(
            str(row.get(key)).strip()
            for key in (
                "marketName", "marketType", "boardName", "symbolType",
                "instrumentType", "groupName", "category", "industryName",
            )
            if isinstance(row.get(key), (str, int, float)) and str(row.get(key)).strip()
        )
        market_class = classify_instrument(name, metadata)
        minimum_rial = minimum_notional_for_instrument(
            market_class, metadata, held_in_portfolio=True
        )
        if minimum_rial <= 1_000_000:
            under_100k += 1
        class_counts[market_class] += 1
        minimum_counts[str(minimum_rial // 10)] += 1
        mapped += 1

    return {
        "status": "PORTFOLIO_HOLDINGS_MAPPED" if unclassified == 0 else "PORTFOLIO_HOLDINGS_PARTIALLY_MAPPED",
        "held_instruments": len(holdings),
        "mapped_instruments": mapped,
        "unclassified_instruments": unclassified,
        "100k_minimum_eligible_instruments": under_100k,
        "market_class_counts": dict(sorted(class_counts.items())),
        "minimum_order_counts_toman": dict(sorted(minimum_counts.items(), key=lambda item: int(item[0]))),
        "sellable_quantity_verified": False,
        "automated_sell_authorized": False,
    }


def first_held_portfolio_symbol(portfolio_structure: object) -> str | None:
    """Return one positive holding's displayed symbol for a read-only UI probe.

    This returns a private, in-memory symbol name only. It never logs or
    persists quantities, and it refuses ambiguous portfolio-grid layouts.
    """
    if not isinstance(portfolio_structure, Mapping):
        return None
    tables = portfolio_structure.get("tables")
    if not isinstance(tables, list):
        return None

    candidates: list[tuple[list[str], list[object], int, int]] = []
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        headers = table.get("headers")
        rows = table.get("rows")
        if not isinstance(headers, list) or not isinstance(rows, list) or not headers:
            continue
        labels = [_normalise_text(value) for value in headers]
        if len(labels) % 2 == 0:
            half = len(labels) // 2
            if labels[:half] == labels[half:]:
                labels = labels[:half]
        symbol_indexes = [
            i for i, label in enumerate(labels)
            if label == "نماد" or label.startswith("نماد ")
        ]
        quantity_indexes = [
            i for i, label in enumerate(labels) if label == "تعداد"
        ]
        if len(symbol_indexes) == 1 and len(quantity_indexes) == 1:
            candidates.append((labels, rows, symbol_indexes[0], quantity_indexes[0]))

    if len(candidates) != 1:
        return None

    labels, rows, symbol_index, quantity_index = candidates[0]
    seen: dict[str, int] = {}
    for raw_row in rows:
        if not isinstance(raw_row, list):
            continue
        row = raw_row
        if len(row) == 2 * len(labels):
            half = len(labels)
            if row[:half] != row[half:]:
                return None
            row = row[:half]
        elif len(row) != len(labels):
            continue
        symbol = str(row[symbol_index] or "").strip()
        quantity = _quantity(row[quantity_index])
        if not symbol or quantity is None:
            continue
        prior = seen.get(_normalise_text(symbol))
        if prior is not None and prior != quantity:
            return None
        seen[_normalise_text(symbol)] = quantity
        if quantity > 0:
            return symbol[:80]
    return None


def verify_portfolio_asset_crosscheck(
    performance_rows: object,
    portfolio_structure: object,
) -> dict[str, Any]:
    """Cross-check broker API asset quantities against the visible portfolio grid.

    The EasyTrader grid repeats pinned columns and can expose the same row via
    multiple DOM selectors. This function collapses only exact structural
    duplicates and returns diagnostics, never the underlying symbol names,
    ISINs or financial values. It does NOT assert that the holdings are
    sellable; open-order reservations and broker validity limits remain
    separate checks.
    """
    blocked = {
        "status": "PORTFOLIO_QUANTITY_CROSSCHECK_BLOCKED",
        "api_rows": 0,
        "ui_unique_rows": 0,
        "matched_rows": 0,
        "mismatched_rows": 0,
        "sellable_quantity_verified": False,
    }
    if not isinstance(performance_rows, list) or not performance_rows:
        return {**blocked, "reason": "PERFORMANCE_ROWS_UNAVAILABLE"}
    if not isinstance(portfolio_structure, Mapping):
        return {**blocked, "reason": "PORTFOLIO_UI_STRUCTURE_UNAVAILABLE"}

    api_by_symbol: dict[str, int] = {}
    for item in performance_rows:
        if not isinstance(item, Mapping):
            return {**blocked, "reason": "PERFORMANCE_ROW_SCHEMA_INVALID"}
        symbol = _normalise_text(item.get("symbolName"))
        quantity = _quantity(item.get("asset"))
        if not symbol or quantity is None:
            return {**blocked, "reason": "API_SYMBOL_OR_ASSET_UNAVAILABLE"}
        if quantity == 0:
            continue
        if symbol in api_by_symbol:
            return {**blocked, "reason": "DUPLICATE_API_SYMBOL"}
        api_by_symbol[symbol] = quantity

    tables = portfolio_structure.get("tables")
    if not isinstance(tables, list):
        return {**blocked, "reason": "PORTFOLIO_UI_TABLES_UNAVAILABLE"}

    candidates: list[tuple[list[str], list[object], int, int]] = []
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        headers = table.get("headers")
        rows = table.get("rows")
        if not isinstance(headers, list) or not isinstance(rows, list) or not headers:
            continue
        header_labels = [_normalise_text(value) for value in headers]
        header_count = len(header_labels)
        if header_count % 2 == 0:
            half = header_count // 2
            if header_labels[:half] == header_labels[half:]:
                header_labels = header_labels[:half]
        symbol_indexes = [
            i for i, label in enumerate(header_labels)
            if label == "نماد" or label.startswith("نماد ")
        ]
        quantity_indexes = [
            i for i, label in enumerate(header_labels)
            if label == "تعداد"
        ]
        if len(symbol_indexes) == 1 and len(quantity_indexes) == 1:
            candidates.append((header_labels, rows, symbol_indexes[0], quantity_indexes[0]))

    if len(candidates) != 1:
        return {**blocked, "api_rows": len(api_by_symbol), "reason": "PORTFOLIO_UI_TABLE_AMBIGUOUS"}

    headers, ui_rows, symbol_index, quantity_index = candidates[0]
    ui_by_symbol: dict[str, int] = {}
    for raw_row in ui_rows:
        if not isinstance(raw_row, list):
            continue
        row = raw_row
        if len(raw_row) == 2 * len(headers):
            half = len(headers)
            if raw_row[:half] != raw_row[half:]:
                return {
                    **blocked,
                    "api_rows": len(api_by_symbol),
                    "reason": "PORTFOLIO_PINNED_COLUMNS_DIVERGED",
                }
            row = raw_row[:half]
        elif len(raw_row) != len(headers):
            # Group/footer rows may expose only a few cells; they are not
            # treated as holdings unless they can match the full schema.
            continue
        symbol = _normalise_text(row[symbol_index])
        quantity = _quantity(row[quantity_index])
        if not symbol or quantity is None:
            continue
        if symbol in ui_by_symbol and ui_by_symbol[symbol] != quantity:
            return {
                **blocked,
                "api_rows": len(api_by_symbol),
                "ui_unique_rows": len(ui_by_symbol),
                "reason": "DUPLICATE_UI_SYMBOL_WITH_DIFFERENT_QUANTITY",
            }
        ui_by_symbol[symbol] = quantity

    if not api_by_symbol:
        return {**blocked, "api_rows": 0, "ui_unique_rows": len(ui_by_symbol), "reason": "NO_POSITIVE_API_HOLDINGS"}

    matched = 0
    mismatched = 0
    for symbol, api_quantity in api_by_symbol.items():
        ui_quantity = ui_by_symbol.get(symbol)
        if ui_quantity is None or ui_quantity != api_quantity:
            mismatched += 1
        else:
            matched += 1
    extra_ui = set(ui_by_symbol) - set(api_by_symbol)
    if extra_ui:
        mismatched += len(extra_ui)

    return {
        "status": "PORTFOLIO_QUANTITIES_MATCHED" if mismatched == 0 and matched == len(api_by_symbol) else "PORTFOLIO_QUANTITY_MISMATCH",
        "api_rows": len(api_by_symbol),
        "ui_unique_rows": len(ui_by_symbol),
        "matched_rows": matched,
        "mismatched_rows": mismatched,
        "sellable_quantity_verified": False,
        "reason": "ASSET_MATCHES_VISIBLE_GRID_ONLY",
    }


def live_portfolio_readiness_summary() -> dict[str, Any]:
    """Read holdings from Mofid and return only aggregate safe metadata."""
    import os
    from .auto_order_broker_snapshot import MofidBrokerSession, BrokerSnapshotError

    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return {"status": "BROKER_CREDENTIALS_MISSING"}
    try:
        with MofidBrokerSession(username, password, headless=True) as session:
            holdings = session._portfolio_holdings(refresh=True)
            return summarise_portfolio_holdings_against_catalogue(
                holdings, session.catalogue_rows()
            )
    except Exception as exc:
        # Never log broker data, response bodies, account amounts, or tokens.
        code = str(exc) if isinstance(exc, BrokerSnapshotError) else type(exc).__name__
        return {
            "status": "BROKER_PORTFOLIO_READ_FAILED",
            "diagnostic_code": code[:100],
            "sellable_quantity_verified": False,
            "automated_sell_authorized": False,
        }


def main() -> int:
    import json
    result = live_portfolio_readiness_summary()
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result.get("status") == "PORTFOLIO_HOLDINGS_MAPPED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
