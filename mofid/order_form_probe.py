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
from urllib.parse import urlparse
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
    offline_mode_detected: bool = False
    offline_related_controls: tuple[dict[str, str], ...] = ()
    visible_ticket_controls: tuple[dict[str, str], ...] = ()
    offline_toggle_diagnostics: tuple[dict[str, str], ...] = ()
    online_buy_mode_confirmed: bool = False
    online_sell_mode_confirmed: bool = False


OFFLINE_CONTROL_PATTERN = re.compile(
    r"آفلاین|آف\s*لاین|شرطی|خارج\s+از\s+(?:ساعت|جلسه)|"
    r"اعتبار\s+سفارش|تاریخ\s+اعتبار|validity|expiry|pre.?market",
    re.IGNORECASE,
)


def find_offline_related_controls(
    controls: list[dict[str, str]] | tuple[dict[str, str], ...],
) -> tuple[dict[str, str], ...]:
    """Return descriptive controls mentioning offline/conditional validity.

    This is metadata inspection only. It never clicks controls or reads field
    values, balances, credentials, or order quantities.
    """
    matches = []
    for item in controls:
        searchable = " ".join(
            str(value) for value in item.values() if isinstance(value, str)
        )
        if OFFLINE_CONTROL_PATTERN.search(searchable):
            matches.append(item)
    return tuple(matches)


TICKET_CONTROL_FIELDS = (
    "tag", "type", "data_cy", "name", "placeholder", "aria_label",
    "label_text", "button_text", "disabled",
    "min_attribute", "max_attribute", "step_attribute",
    "class_name", "aria_pressed", "aria_selected",
)


def sanitise_visible_ticket_control(
    row: object,
    *,
    side: str,
) -> dict[str, str] | None:
    """Keep control labels and static HTML constraints; never keep live values."""
    if not isinstance(row, dict) or side not in {"BUY", "SELL"}:
        return None
    clean = {
        key: str(row.get(key) or "")[:80]
        for key in TICKET_CONTROL_FIELDS
        if key in row and isinstance(row.get(key), (str, int, float, bool))
    }
    clean["side"] = side
    return clean


def inspect_visible_ticket_controls(page, side: str) -> list[dict[str, str]]:
    """Capture controls marked as part of this order ticket, never live values."""
    if side not in {"BUY", "SELL"}:
        return []
    selector = (
        '[data-cy*="order-form"], '
        f'button.order-form-{side.lower()}-tab, '
        f'[data-cy="oms-order-form-submit-button-{side.lower()}"]'
    )
    try:
        rows = page.locator(selector).evaluate_all(
            """elements => elements.filter(element => {
              const rect = element.getBoundingClientRect();
              const style = getComputedStyle(element);
              return rect.width > 0 && rect.height > 0 &&
                style.display !== "none" && style.visibility !== "hidden";
            }).slice(0, 80).map(element => {
              const label = element.labels && element.labels.length
                ? [...element.labels].map(node =>
                    (node.innerText || node.textContent || "").replace(/\\s+/g," ").trim()
                  ).join(" ").slice(0,80)
                : "";
              return {
                tag: String(element.tagName || "").toLowerCase().slice(0,12),
                type: String(element.getAttribute("type") || "").slice(0,24),
                data_cy: String(element.getAttribute("data-cy") || "").slice(0,80),
                name: String(element.getAttribute("name") || "").slice(0,80),
                placeholder: String(element.getAttribute("placeholder") || "").slice(0,80),
                aria_label: String(element.getAttribute("aria-label") || "").slice(0,80),
                label_text: label,
                button_text: String(element.innerText || element.textContent || "")
                  .replace(/\\s+/g," ").trim().slice(0,80),
                disabled: String(Boolean(element.disabled)),
                min_attribute: String(element.getAttribute("min") || "").slice(0,40),
                max_attribute: String(element.getAttribute("max") || "").slice(0,40),
                step_attribute: String(element.getAttribute("step") || "").slice(0,40),
                class_name: String(typeof element.className === "string" ? element.className : "").slice(0,100),
                aria_pressed: String(element.getAttribute("aria-pressed") || "").slice(0,24),
                aria_selected: String(element.getAttribute("aria-selected") || "").slice(0,24)
              };
            })"""
        )
    except Exception:
        return []
    clean = []
    for row in rows if isinstance(rows, list) else []:
        item = sanitise_visible_ticket_control(row, side=side)
        if item is not None:
            clean.append(item)
    return clean


def get_catalogue_probe_symbol(
    symbols: list[dict],
    rank: int = 0,
) -> str | None:
    """Choose an active cash-market symbol from the broker catalogue for UI inspection."""
    if rank < 0:
        return None
    eligible = []
    for market_class in ("equity", "gold_silver", "fixed_income"):
        for item in symbols:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if (
                item.get("is_active") is True
                and item.get("market_class") == market_class
                and name
            ):
                eligible.append(name)
    unique = list(dict.fromkeys(eligible))
    return unique[rank] if rank < len(unique) else None


def get_catalogue_probe_symbol_for_class(
    symbols: list[dict],
    market_class: str,
    rank: int = 0,
) -> str | None:
    """Choose one active broker-listed symbol from an exact, preclassified asset class."""
    if rank < 0 or not isinstance(market_class, str) or not market_class.strip():
        return None
    eligible = []
    seen = set()
    for item in symbols:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if (
            item.get("is_active") is True
            and item.get("market_class") == market_class
            and name
            and name not in seen
        ):
            seen.add(name)
            eligible.append(name)
    return eligible[rank] if rank < len(eligible) else None


def _active_order_mode_confirmed(
    controls: list[dict[str, str]],
    *,
    side: str,
    label: str,
) -> bool:
    """Require one unambiguous active order-mode tab for the requested side."""
    if side not in {"BUY", "SELL"} or label not in {"عادی", "آفلاین", "هوشمند"}:
        return False
    tab_class = f"order-form-{side.lower()}-tab"
    matches = [
        item for item in controls
        if item.get("button_text", "").strip() == label
        and tab_class in item.get("class_name", "")
    ]
    return (
        len(matches) == 1
        and "active" in matches[0].get("class_name", "").split()
        and matches[0].get("disabled") == "false"
    )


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



def _offline_button_metadata(button) -> dict[str, str]:
    """Capture non-sensitive attributes from an exact offline mode selector."""
    try:
        value = button.evaluate(
            """element => ({
              text: String(element.innerText || element.textContent || "").replace(/\\s+/g," ").trim().slice(0,40),
              tag: String(element.tagName || "").toLowerCase().slice(0,12),
              type: String(element.getAttribute("type") || "").slice(0,20),
              class_name: String(typeof element.className === "string" ? element.className : "").slice(0,100),
              aria_pressed: String(element.getAttribute("aria-pressed") || "").slice(0,24),
              aria_selected: String(element.getAttribute("aria-selected") || "").slice(0,24),
              disabled: String(Boolean(element.disabled))
            })"""
        )
    except Exception:
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(key): str(item or "")[:100]
        for key, item in value.items()
        if key in {"text", "tag", "type", "class_name", "aria_pressed", "aria_selected", "disabled"}
    }


def _probe_offline_mode_button(page, side: str) -> dict[str, str]:
    """Select the visible 'آفلاین' mode control while blocking API mutations.

    This is only a mode selector (type=button). Any API POST/PUT/PATCH/DELETE
    triggered during this isolated click is aborted and recorded by path only.
    No price/quantity is entered and no final order-submit control is clicked.
    """
    selector = f"button.order-form-{side.lower()}-tab"
    buttons = page.locator(selector)
    candidate = None
    try:
        for index in range(buttons.count()):
            button = buttons.nth(index)
            if button.is_visible() and (button.inner_text(timeout=1_000) or "").strip() == "آفلاین":
                candidate = button
                break
    except Exception:
        return {"side": side, "status": "BUTTON_SCAN_FAILED"}

    if candidate is None:
        return {"side": side, "status": "OFFLINE_BUTTON_NOT_FOUND"}

    before = _offline_button_metadata(candidate)
    if before.get("type") != "button" or before.get("disabled") != "false":
        return {"side": side, "status": "OFFLINE_CONTROL_NOT_SAFE_TO_TOGGLE"}

    blocked: list[str] = []

    def guard_api_mutations(route) -> None:
        request = route.request
        method = str(request.method or "GET").upper()
        parsed = urlparse(str(request.url))
        host = (parsed.hostname or "").lower()
        if (
            host == "api-mts.orbis.easytrader.ir"
            and parsed.path.startswith("/")
            and method not in {"GET", "HEAD", "OPTIONS"}
        ):
            blocked.append(method + " " + parsed.path[:160])
            route.abort()
        else:
            route.continue_()

    try:
        page.route("**/*", guard_api_mutations)
        candidate.click(timeout=5_000)
        page.wait_for_timeout(350)
        # Re-find the button after React re-render; never rely on the stale locator.
        after = _offline_button_metadata(candidate) if candidate.count() else {}
        new_controls = inspect_visible_ticket_controls(page, side)
        relevant = [
            item for item in new_controls
            if item.get("button_text") in {"آفلاین", "عادی", "هوشمند", "ارسال خرید", "ارسال فروش"}
            or item.get("name")
            or item.get("data_cy")
            or item.get("placeholder")
        ]
        return {
            "side": side,
            "status": "TOGGLED_FOR_INSPECTION",
            "before_class": before.get("class_name", ""),
            "after_class": after.get("class_name", ""),
            "before_aria_pressed": before.get("aria_pressed", ""),
            "after_aria_pressed": after.get("aria_pressed", ""),
            "before_aria_selected": before.get("aria_selected", ""),
            "after_aria_selected": after.get("aria_selected", ""),
            "changed": str(
                before.get("class_name") != after.get("class_name")
                or before.get("aria_pressed") != after.get("aria_pressed")
                or before.get("aria_selected") != after.get("aria_selected")
            ).lower(),
            "control_summary": json.dumps(relevant[:30], ensure_ascii=False, sort_keys=True)[:5000],
            "blocked_mutations": json.dumps(blocked[:10], ensure_ascii=False),
        }
    except Exception as exc:
        return {
            "side": side,
            "status": "TOGGLE_INSPECTION_FAILED",
            "error_code": type(exc).__name__[:80],
            "blocked_mutations": json.dumps(blocked[:10], ensure_ascii=False),
        }
    finally:
        try:
            page.unroute("**/*", guard_api_mutations)
        except Exception:
            pass
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass


def _visible(page, selector: str) -> bool:
    try:
        locator = page.locator(selector)
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def _probe_ticket(
    page,
    panel_selector: str,
    submit_selector: str,
    symbol: str,
    side: str,
    controls: list[dict[str, str]],
    offline_diagnostics: list[dict[str, str]],
) -> bool:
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

        controls.extend(inspect_visible_ticket_controls(page, side))
        ready = (
            _visible(page, PRICE_INPUT)
            and _visible(page, QUANTITY_INPUT)
            and _visible(page, submit_selector)
        )
        if ready:
            # Offline is a distinct, non-submit mode button. Probe the toggle with
            # API mutation methods blocked, then close the disposable draft ticket.
            offline_diagnostics.append(_probe_offline_mode_button(page, side))
        return ready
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

        visible_controls: list[dict[str, str]] = []
        offline_diagnostics: list[dict[str, str]] = []
        buy_ready = _probe_ticket(
            page, BUY_PANEL, BUY_SUBMIT, selected_symbol, "BUY",
            visible_controls, offline_diagnostics,
        )
        sell_ready = _probe_ticket(
            page, SELL_PANEL, SELL_SUBMIT, selected_symbol, "SELL",
            visible_controls, offline_diagnostics,
        )
        offline_controls = find_offline_related_controls(visible_controls)
        return OrderFormProbeResult(
            True,
            True,
            buy_ready,
            sell_ready,
            offline_mode_detected=bool(offline_controls),
            offline_related_controls=offline_controls,
            visible_ticket_controls=tuple(visible_controls[:80]),
            offline_toggle_diagnostics=tuple(offline_diagnostics[:4]),
            online_buy_mode_confirmed=_active_order_mode_confirmed(
                visible_controls, side="BUY", label="عادی"
            ),
            online_sell_mode_confirmed=_active_order_mode_confirmed(
                visible_controls, side="SELL", label="عادی"
            ),
        )
    except Exception:
        return OrderFormProbeResult(True, False, False, False)
    finally:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
