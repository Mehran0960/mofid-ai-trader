"""Privacy-safe summaries for private Mofid account UI diagnostics.

Never return dynamic labels, button text, order IDs, symbols, quantities, prices,
or href query strings from an authenticated account page into public logs.
"""
from __future__ import annotations

from collections.abc import Mapping


def summarise_conditional_order_page(probe: object) -> dict[str, object]:
    """Return counts/status only; strip all dynamic order-row content."""
    if not isinstance(probe, Mapping):
        probe = {}

    raw_status = str(probe.get("status") or "UNKNOWN").strip().upper()
    status = raw_status if raw_status.replace("_", "").isalnum() and len(raw_status) <= 60 else "UNKNOWN"

    raw_path = str(probe.get("path") or "").split("?", 1)[0].split("#", 1)[0]
    known_paths = {
        "/menu/conditional",
        "/main-menu(sidebar-menu/conditional)",
    }
    path = raw_path if raw_path in known_paths else "OTHER"

    controls = probe.get("controls")
    controls = controls if isinstance(controls, list) else []
    links = probe.get("links")
    links = links if isinstance(links, list) else []

    # Count distinct UI order-row containers without retaining their dynamic IDs.
    order_rows = {
        str(item.get("data_cy"))
        for item in controls
        if isinstance(item, Mapping)
        and str(item.get("data_cy") or "").startswith("order-list-item-container-")
    }

    return {
        "status": status,
        "path": path,
        "control_count": len(controls),
        "link_count": len(links),
        "order_item_count": len(order_rows),
    }
