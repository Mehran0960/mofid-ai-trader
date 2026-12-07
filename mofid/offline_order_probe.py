"""Read-only diagnostics for EasyTrader's offline-order list endpoints.

This probe performs GET requests only. It never creates, edits, or cancels an
order and never stores or returns order/account field values.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

API_BASE = "https://api-mts.orbis.easytrader.ir"
OFFLINE_ORDER_READ_PATHS = (
    "/algo/api/offline/order/active",
    "/algo/api/order/active",
)


def summarise_order_response(path: str, status: int, payload: object) -> dict[str, Any]:
    """Describe only response shape; never copy order IDs or values."""
    result: dict[str, Any] = {
        "method": "GET",
        "path": path,
        "http_status": int(status),
        "body_type": "unknown",
        "top_level_keys": [],
        "list_fields": [],
        "list_counts": {},
        "row_field_names": [],
        "row_types": [],
        "row_enum_values": {},
    }
    if status != 200:
        result["body_type"] = "unavailable"
        return result

    if isinstance(payload, Mapping):
        result["body_type"] = "object"
        result["top_level_keys"] = sorted(
            str(key)[:80] for key in payload.keys() if isinstance(key, str)
        )[:80]
        list_fields = [
            (str(key), value)
            for key, value in payload.items()
            if isinstance(key, str) and isinstance(value, list)
        ]
    elif isinstance(payload, list):
        result["body_type"] = "array"
        result["list_fields"] = ["$"]
        list_fields = [("$", payload)]
    else:
        result["body_type"] = type(payload).__name__[:40]
        list_fields = []

    result["list_fields"] = sorted(name[:80] for name, _ in list_fields)[:40]
    result["list_counts"] = {
        name[:80]: len(rows)
        for name, rows in list_fields
        if isinstance(rows, list)
    }
    field_names: set[str] = set()
    row_types: set[str] = set()
    enum_values: dict[str, set[str]] = {
        "side": set(), "state": set(), "draftState": set(),
        "descriptionCode": set(),
    }
    for _, rows in list_fields:
        for row in rows[:10] if isinstance(rows, Sequence) else []:
            row_types.add(type(row).__name__[:40])
            if not isinstance(row, Mapping):
                continue
            nested = row.get("order")
            candidates = [row]
            if isinstance(nested, Mapping):
                candidates.append(nested)
            for candidate in candidates:
                for key in candidate.keys():
                    if isinstance(key, str) and key and len(key) <= 80:
                        field_names.add(key)
                for key in enum_values:
                    value = candidate.get(key)
                    if isinstance(value, (str, int)) and str(value).strip():
                        enum_values[key].add(str(value).strip()[:60])
    result["row_field_names"] = sorted(field_names)[:100]
    result["row_types"] = sorted(row_types)[:20]
    result["row_enum_values"] = {
        key: sorted(values)[:12]
        for key, values in enum_values.items() if values
    }
    return result



def extract_offline_order_rows(payload: object) -> list[dict[str, Any]]:
    """Return a narrow, typed order identity projection for private reconciliation.

    Callers must keep returned values private. Unknown fields and raw response
    bodies are never retained.
    """
    if not isinstance(payload, Mapping):
        return []
    rows = payload.get("orderItemDto")
    if not isinstance(rows, list):
        return []
    output: list[dict[str, Any]] = []
    for item in rows[:200]:
        if not isinstance(item, Mapping):
            continue
        row: dict[str, Any] = {}
        for target, names in {
            "draft_id": ("draftId",),
            "parent_id": ("parentId",),
            "draft_state": ("draftState",),
            "state": ("state",),
            "symbol_isin": ("symbolIsin", "customerIsin"),
            "side": ("side",),
            "sent_datetime": ("sentDatetime",),
            "description_code": ("descriptionCode",),
        }.items():
            for name in names:
                value = item.get(name)
                if isinstance(value, (str, int)) and str(value).strip():
                    row[target] = str(value).strip()[:100]
                    break
        for target, names in {
            "price": ("price",),
            "volume": ("volume",),
            "volume_done": ("volumeDone",),
        }.items():
            for name in names:
                value = item.get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if value >= 0 and value == value and abs(value) != float("inf"):
                        row[target] = int(value) if float(value).is_integer() else value
                        break
                elif isinstance(value, str):
                    try:
                        number = float(value)
                    except ValueError:
                        continue
                    if number >= 0 and number == number and abs(number) != float("inf"):
                        row[target] = int(number) if number.is_integer() else number
                        break
        if row:
            output.append(row)
    return output


def offline_order_ids(rows: Sequence[Mapping[str, Any]]) -> set[str]:
    """Return only stable draft identifiers for duplicate prevention."""
    return {
        str(row.get("draft_id")).strip()
        for row in rows
        if isinstance(row, Mapping) and str(row.get("draft_id") or "").strip()
    }



def read_active_offline_order_rows(
    request_context: Any,
    bearer_token: str,
    *,
    api_base: str = API_BASE,
) -> list[dict[str, Any]]:
    """Read the broker's active offline-order list for private reconciliation."""
    if not isinstance(bearer_token, str) or len(bearer_token) < 64:
        raise RuntimeError("OFFLINE_ORDER_AUTH_UNAVAILABLE")
    response = request_context.get(
        api_base.rstrip("/") + "/algo/api/offline/order/active",
        headers={
            "Authorization": "Bearer " + bearer_token,
            "Accept": "application/json",
            "Accept-Language": "fa",
            "Origin": "https://d.easytrader.ir",
            "Referer": "https://d.easytrader.ir/",
        },
        timeout=15_000,
    )
    if int(response.status) != 200:
        raise RuntimeError("OFFLINE_ORDER_LIST_HTTP_" + str(response.status))
    try:
        payload = response.json()
    except Exception as exc:
        raise RuntimeError("OFFLINE_ORDER_LIST_INVALID_JSON") from exc
    if not isinstance(payload, Mapping) or not isinstance(payload.get("orderItemDto"), list):
        raise RuntimeError("OFFLINE_ORDER_LIST_SCHEMA_INVALID")
    return extract_offline_order_rows(payload)



def probe_offline_order_endpoints(
    request_context: Any,
    bearer_token: str,
    *,
    api_base: str = API_BASE,
) -> list[dict[str, Any]]:
    """Probe the known active offline-order routes using GET only."""
    if not isinstance(bearer_token, str) or len(bearer_token) < 64:
        return [
            {
                "method": "GET",
                "path": path,
                "http_status": None,
                "error_code": "AUTH_TOKEN_UNAVAILABLE",
            }
            for path in OFFLINE_ORDER_READ_PATHS
        ]

    headers = {
        "Authorization": "Bearer " + bearer_token,
        "Accept": "application/json",
        "Accept-Language": "fa",
        "Origin": "https://d.easytrader.ir",
        "Referer": "https://d.easytrader.ir/",
    }
    summaries: list[dict[str, Any]] = []
    for path in OFFLINE_ORDER_READ_PATHS:
        try:
            response = request_context.get(
                api_base.rstrip("/") + path,
                headers=headers,
                timeout=15_000,
            )
            try:
                payload = response.json()
            except Exception:
                payload = None
            summaries.append(
                summarise_order_response(path, int(response.status), payload)
            )
        except Exception as exc:
            summaries.append(
                {
                    "method": "GET",
                    "path": path,
                    "http_status": None,
                    "error_code": type(exc).__name__[:80],
                }
            )
    return summaries
