"""Read-only helpers for choosing a Mofid catalogue symbol and sanitising UI metadata."""
from __future__ import annotations

import json
from typing import Any

from .market_sessions import classify_instrument

API_BASE = "https://api-mts.orbis.easytrader.ir"
APP_URL = "https://d.easytrader.ir/"


def load_active_probe_symbols(
    context: Any,
    bearer_token: str,
    *,
    api_base: str = API_BASE,
    app_url: str = APP_URL,
) -> tuple[list[dict[str, object]], str]:
    """Read active instrument identities from the authenticated Mofid catalogue."""
    if not isinstance(bearer_token, str) or len(bearer_token) < 64:
        return [], "CATALOGUE_AUTH_UNAVAILABLE"
    headers = {
        "Authorization": "Bearer " + bearer_token,
        "Accept": "application/json",
        "Accept-Language": "fa",
        "Origin": "https://d.easytrader.ir",
        "Referer": app_url,
        "Content-Type": "application/json",
    }
    try:
        response = context.request.post(
            api_base.rstrip("/") + "/symbols/api/symbols/all",
            data=json.dumps({"hash": "null"}),
            headers=headers,
            timeout=10_000,
        )
        if int(response.status) != 200:
            return [], "CATALOGUE_HTTP_" + str(response.status)
        payload = response.json()
        rows = payload.get("symbols") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return [], "CATALOGUE_SCHEMA_INVALID"

        symbols: list[dict[str, object]] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            isin = str(row.get("symbolIsin") or "").strip()
            if not isin or isin in seen:
                continue
            seen.add(isin)
            name = str(row.get("symbolName") or row.get("symbolTitle") or "").strip()
            if not name:
                continue
            metadata = " ".join(
                str(row.get(key)).strip()
                for key in (
                    "marketName", "marketType", "boardName", "symbolType",
                    "instrumentType", "groupName", "category", "industryName",
                )
                if isinstance(row.get(key), (str, int, float))
                and str(row.get(key)).strip()
            )
            symbols.append({
                "name": name[:80],
                "market_class": classify_instrument(name, metadata),
                "is_active": row.get("isActive") is True,
            })
        return symbols, "OK"
    except Exception as exc:
        return [], "CATALOGUE_" + type(exc).__name__


def safe_ticket_diagnostics(controls: object) -> list[dict[str, str]]:
    """Retain static labels/HTML constraints only; never retain live form values."""
    if not isinstance(controls, (list, tuple)):
        return []
    allowed = {
        "tag", "type", "data_cy", "name", "placeholder", "aria_label",
        "label_text", "button_text", "disabled",
        "min_attribute", "max_attribute", "step_attribute", "side",
    }
    cleaned = []
    for item in controls[:80]:
        if not isinstance(item, dict):
            continue
        cleaned_item = {
            key: str(item.get(key) or "")[:80]
            for key in allowed
            if key in item
        }
        # UI containers sometimes include dynamic balance/price/holding text in
        # their rendered innerText. Only emit fixed mode/action labels.
        fixed_labels = {
            "عادی", "هوشمند", "آفلاین",
            "ارسال خرید", "ارسال فروش", "پیش‌نویس",
        }
        button_text = str(cleaned_item.get("button_text") or "").strip()
        cleaned_item["button_text"] = (
            button_text if button_text in fixed_labels else ""
        )
        for field in ("label_text", "placeholder", "aria_label"):
            value = str(cleaned_item.get(field) or "")
            if any(char.isdigit() for char in value) or any(
                char in value for char in "۰۱۲۳۴۵۶۷۸۹"
            ):
                cleaned_item[field] = ""
        cleaned.append(cleaned_item)
    return cleaned
