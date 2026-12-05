"""Read-only validation of EasyTrader buy/sell ticket controls.

Opens each order ticket for one public liquid symbol, checks the header,
price/quantity inputs and side-specific submit control, then leaves without
clicking the final submit button. It never reads balances or order history.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

MARKET_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev/latest?limit=20"

SEARCH_MENU = 'li[data-cy="search-menu-icon"]'
SEARCH_INPUT = 'input[data-cy="layout-search-input"]'
SEARCH_ITEMS = '[data-cy^="search-item-name-"]'
BUY_PANEL = '[data-cy="order-buy-btn"]'
SELL_PANEL = '[data-cy="order-sell-btn"]'
FORM_SYMBOL = '[data-cy="order-form-header-symbol-name"]'
PRICE_INPUT = 'input[data-cy="order-form-input-price"]'
QUANTITY_INPUT = 'input[data-cy="order-form-input-quantity"]'
BUY_SUBMIT = '[data-cy="oms-order-form-submit-button-buy"]'
SELL_SUBMIT = '[data-cy="oms-order-form-submit-button-sell"]'


@dataclass(frozen=True)
class OrderFormProbeResult:
    symbol_available: bool
    symbol_selected: bool
    buy_form_ready: bool
    sell_form_ready: bool


def get_top_market_symbol(rank: int = 0) -> str | None:
    request = urllib.request.Request(
        MARKET_URL,
        headers={"Accept": "application/json", "User-Agent": "mofid-ui-form-probe/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.loads(response.read(256_000).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    candidates = []
    for row in rows:
        symbol = str(row.get("symbol") or "").strip()
        code = str(row.get("ins_code") or "")
        if symbol and re.fullmatch(r"\d{5,24}", code):
            candidates.append(symbol)
    if 0 <= rank < len(candidates):
        return candidates[rank]
    return None


def _visible(page, selector: str) -> bool:
    try:
        locator = page.locator(selector)
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def _probe_ticket(page, panel_selector: str, submit_selector: str, symbol: str) -> bool:
    try:
        panel = page.locator(panel_selector)
        if panel.count() == 0 or not panel.first.is_visible():
            return False
        panel.first.click(timeout=5_000)
        header = page.locator(FORM_SYMBOL)
        header.wait_for(state="visible", timeout=10_000)
        header_text = header.first.inner_text(timeout=3_000).strip()
        if symbol not in header_text:
            page.keyboard.press("Escape")
            return False

        return (
            _visible(page, PRICE_INPUT)
            and _visible(page, QUANTITY_INPUT)
            and _visible(page, submit_selector)
        )
    except Exception:
        return False
    finally:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass


def probe_order_forms(page, symbol: str | None = None) -> OrderFormProbeResult:
    """Open and inspect buy and sell tickets, but never submit an order."""
    selected_symbol = symbol or get_top_market_symbol()
    if not selected_symbol:
        return OrderFormProbeResult(False, False, False, False)

    if not _visible(page, SEARCH_MENU):
        return OrderFormProbeResult(True, False, False, False)
    try:
        page.locator(SEARCH_MENU).click(timeout=5_000)
        search = page.locator(SEARCH_INPUT)
        search.wait_for(state="visible", timeout=8_000)
        search.fill(selected_symbol)
        items = page.locator(SEARCH_ITEMS)

        chosen = None
        for _ in range(20):
            count = items.count()
            for index in range(count):
                item = items.nth(index)
                data_cy = item.get_attribute("data-cy") or ""
                if data_cy == f"search-item-name-{selected_symbol}":
                    chosen = item
                    break
            if chosen is not None:
                break
            page.wait_for_timeout(250)

        if chosen is None:
            return OrderFormProbeResult(True, False, False, False)
        chosen.click(timeout=5_000)

        header_wait = page.locator(FORM_SYMBOL)
        page.locator(BUY_PANEL).wait_for(state="visible", timeout=10_000)
        page.locator(SELL_PANEL).wait_for(state="visible", timeout=10_000)

        buy_ready = _probe_ticket(page, BUY_PANEL, BUY_SUBMIT, selected_symbol)
        sell_ready = _probe_ticket(page, SELL_PANEL, SELL_SUBMIT, selected_symbol)
        return OrderFormProbeResult(True, True, buy_ready, sell_ready)
    except Exception:
        return OrderFormProbeResult(True, False, False, False)
    finally:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
