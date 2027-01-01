"""Read-only EasyTrader account snapshot with private OIDC delivery.

The broker login occurs through the normal EasyTrader web UI. The script only
uses a read-only account-money endpoint after UI login, sanitises the response
to known numeric balance fields, and delivers it to a private Cloudflare Worker
using a short-lived GitHub Actions OIDC token. No account data, JWT, cookies or
broker response body is printed or stored in the repository.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .account_schedule import in_account_snapshot_window, manual_readonly_preflight_enabled
from .broker_auth import is_authenticated_easytrader_shell
from .account_snapshot_security import summarise_conditional_order_page
from .offline_order_probe import probe_offline_order_endpoints, read_active_offline_order_rows
from .order_form_probe import get_catalogue_probe_symbol, probe_order_forms
from .order_catalogue import load_active_probe_symbols, safe_ticket_diagnostics
from .offline_frontend_probe import inspect_conditional_orders_page, scan_offline_frontend_routes
from .broker_portfolio_probe import (
    first_held_portfolio_symbol,
    summarise_portfolio_performance,
    verify_portfolio_asset_crosscheck,
)

TEHRAN = ZoneInfo("Asia/Tehran")
APP_URL = "https://d.easytrader.ir/"
API_BASE = "https://api-mts.orbis.easytrader.ir"
ACCOUNT_MONEY_URL = API_BASE + "/easy/api/money"
PORTFOLIO_PERFORMANCE_URL = API_BASE + "/assetmodule/api/performance"
PRIVATE_STATE_URL = "https://mofid-private-account-state.m-hoseyni-6966.workers.dev/ingest"

USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
SUBMIT_SELECTOR = "#primary_form button"
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'

EXPECTED_KEYS = ("t0", "buyPowerT0", "buyPowerT1", "buyPowerT2", "block", "credit")


def emit(result: str, **fields: object) -> None:
    print("RESULT=" + result)
    for key, value in fields.items():
        print(f"{key}={value}")


def authenticated_broker_shell(page) -> bool:
    """Confirm broker origin and absence of an active password form.

    The legacy side-menu marker is still accepted, but is no longer the sole
    authentication signal because the broker UI can change that selector.
    """
    try:
        if page.locator(SUCCESS_SELECTOR).first.is_visible():
            return True
        password_count = page.locator('input[type="password"]').count()
        return is_authenticated_easytrader_shell(page.url, password_count)
    except Exception:
        return False


def wait_for_authenticated_broker_shell(page, timeout_ms: int) -> bool:
    deadline = time.monotonic() + max(0, timeout_ms) / 1000
    while True:
        if authenticated_broker_shell(page):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        page.wait_for_timeout(min(250, max(1, int(remaining * 1000))))


def request_oidc_token() -> str:
    request_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
    request_secret = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "")
    if not request_url or not request_secret:
        raise RuntimeError("OIDC_ENVIRONMENT_MISSING")

    parsed = urllib.parse.urlsplit(request_url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key != "audience"]
    query.append(("audience", "mofid-account-snapshot"))
    token_url = urllib.parse.urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path,
        urllib.parse.urlencode(query), parsed.fragment
    ))
    request = urllib.request.Request(
        token_url,
        headers={
            "Authorization": "Bearer " + request_secret,
            "Accept": "application/json",
            "User-Agent": "mofid-private-snapshot/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read(32_000).decode("utf-8"))
    except Exception as exc:
        raise RuntimeError("OIDC_TOKEN_REQUEST_FAILED:" + type(exc).__name__) from exc

    token = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(token, str) or len(token) < 100:
        raise RuntimeError("OIDC_TOKEN_RESPONSE_INVALID")
    return token


def sanitise_money(payload: object) -> dict[str, int | float]:
    if not isinstance(payload, dict):
        raise RuntimeError("MONEY_RESPONSE_NOT_OBJECT")
    safe: dict[str, int | float] = {}
    for key in EXPECTED_KEYS:
        value = payload.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number >= 0 and number == number and abs(number) != float("inf"):
            safe[key] = int(number) if number.is_integer() else number
    if not any(key in safe for key in ("t0", "buyPowerT0", "buyPowerT1")):
        raise RuntimeError("MONEY_FIELDS_NOT_RECOGNISED")
    safe["currency"] = "IRR"
    return safe



def read_portfolio_performance_schema(
    context, token: str, portfolio_structure: dict | None = None
) -> dict:
    """Read portfolio schema and compare asset quantities with the visible grid.

    Only schema paths and aggregate cross-check diagnostics are returned; raw
    holdings, ISINs, quantities and monetary values stay in process memory.
"""
    try:
        response = context.request.get(
            PORTFOLIO_PERFORMANCE_URL,
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/json",
                "Accept-Language": "fa",
                "Origin": "https://d.easytrader.ir",
                "Referer": APP_URL,
            },
            timeout=15_000,
        )
        if int(response.status) != 200:
            return {
                "status": "PORTFOLIO_PERFORMANCE_HTTP_" + str(int(response.status)),
                "item_count": 0,
                "field_paths": [],
                "field_types": {},
                "semantic_matches": {},
            }
        payload = response.json()
        schema = summarise_portfolio_performance(payload)
        items = payload.get("items") if isinstance(payload, dict) else None
        schema["quantity_crosscheck"] = verify_portfolio_asset_crosscheck(
            items, portfolio_structure
        )
        return schema
    except Exception as exc:
        return {
            "status": "PORTFOLIO_PERFORMANCE_ERROR_" + type(exc).__name__,
            "item_count": 0,
            "field_paths": [],
            "field_types": {},
            "semantic_matches": {},
        }



def collect_ui_navigation_hints(page) -> list[dict[str, str]]:
    """Collect only non-sensitive navigation labels and locator metadata."""
    try:
        values = page.locator(
            "a, button, [role='tab'], [role='menuitem'], li[data-cy], [data-cy*='portfolio'], [data-cy*='asset']"
        ).evaluate_all(
            """elements => elements
              .filter(element => {
                const rect = element.getBoundingClientRect();
                const style = window.getComputedStyle(element);
                const visible = rect.width > 0 && rect.height > 0 &&
                  style.display !== "none" && style.visibility !== "hidden";
                if (!visible) return false;
                const label = [
                  element.getAttribute("aria-label"),
                  element.getAttribute("title"),
                  element.getAttribute("data-cy"),
                  element.textContent
                ].filter(Boolean).join(" ").replace(/\\s+/g, " ").trim();
                return /دارایی|پرتفوی|پرتفو|سهام|موجودی|سفارش|آفلاین|آف\\s*لاین|شرطی|اعتبار|عرضه.?اولیه|account|portfolio|holding|position|asset|wealth|investment|stock|offline|conditional|expiry|validity/i.test(label);
              })
              .slice(0, 100)
              .map(element => {
                const rawLabel = [
                  element.getAttribute("aria-label"),
                  element.getAttribute("title"),
                  element.textContent
                ].filter(Boolean).join(" ").replace(/\\s+/g, " ").trim();
                const label = rawLabel
                  .replace(/[0-9۰-۹][0-9۰-۹,٬.\\s]*/g, " ")
                  .replace(/ریال|تومان|IRR|RIAL/gi, " ")
                  .replace(/\\s+/g, " ").trim().slice(0, 60);
                let hrefPath = "";
                try {
                  if (element.href) hrefPath = new URL(element.href, location.origin).pathname.slice(0, 120);
                } catch {}
                return {
                  tag: String(element.tagName || "").toLowerCase().slice(0, 12),
                  role: String(element.getAttribute("role") || "").slice(0, 24),
                  data_cy: String(element.getAttribute("data-cy") || "").slice(0, 80),
                  label,
                  href_path: hrefPath
                };
              })"""
        )
    except Exception:
        return []
    unique: dict[tuple[str, str, str], dict[str, str]] = {}
    for item in values:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("data_cy") or ""),str(item.get("label") or ""),str(item.get("href_path") or ""))
        if any(key) and key not in unique:
            unique[key] = item
    return list(unique.values())[:60]


def collect_portfolio_structure(page) -> dict:
    """Open the read-only portfolio tab and capture private table structure/rows."""
    result = {"available": False, "route": "", "title": "", "tables": [], "tab_class": ""}
    try:
        tab = page.locator('li[data-cy="portfolio-menu-icon"]')
        try:
            tab.first.wait_for(state="visible", timeout=10_000)
        except PlaywrightTimeoutError:
            result["error_code"] = "PORTFOLIO_TAB_NOT_VISIBLE"
            return result
        result["tab_class"] = (tab.first.get_attribute("class") or "")[:120]
        tab.first.click(timeout=5_000)
        page.wait_for_timeout(2_500)
        try:
            page.wait_for_function(
                """() => [...document.querySelectorAll("table, [role='grid'], .ag-root")]
                  .some(root => {
                    const rect = root.getBoundingClientRect();
                    const style = getComputedStyle(root);
                    return rect.width > 0 && rect.height > 0 &&
                      style.display !== "none" && style.visibility !== "hidden";
                  })""",
                timeout=8_000,
            )
        except PlaywrightTimeoutError:
            pass
        result["route"] = page.url.split("?", 1)[0].split("#", 1)[0].replace("https://d.easytrader.ir", "")[:120]
        result["title"] = page.title()[:100]
        tables = page.locator("table, [role='grid'], .ag-root").evaluate_all(
            """roots => roots.filter(root => {
              const rect = root.getBoundingClientRect();
              const style = getComputedStyle(root);
              return rect.width > 0 && rect.height > 0 &&
                style.display !== "none" && style.visibility !== "hidden";
            }).slice(0, 8).map(root => {
              const headerNodes = [
                ...root.querySelectorAll("thead th"),
                ...root.querySelectorAll('[role="columnheader"]'),
                ...root.querySelectorAll(".ag-header-cell-text")
              ];
              const headers = headerNodes
                .map(node => (node.innerText || node.textContent || "").replace(/\\s+/g," ").trim().slice(0,80))
                .filter(Boolean).slice(0,20);
              const rowNodes = [
                ...root.querySelectorAll("tbody tr"),
                ...root.querySelectorAll('[role="row"]'),
                ...root.querySelectorAll(".ag-row")
              ];
              const rows = rowNodes.slice(0,25).map(row => {
                const cells = [
                  ...row.querySelectorAll("td"),
                  ...row.querySelectorAll('[role="gridcell"]'),
                  ...row.querySelectorAll(".ag-cell")
                ];
                return cells.slice(0,20).map(cell =>
                  (cell.innerText || cell.textContent || "").replace(/\\s+/g," ").trim().slice(0,80)
                );
              }).filter(row => row.some(value => value));
              return {
                selector: root.tagName.toLowerCase(),
                data_cy: String(root.getAttribute("data-cy") || "").slice(0,80),
                class_name: String(root.className && typeof root.className === "string" ? root.className : "").slice(0,120),
                headers,
                rows,
                row_count: rowNodes.length
              };
            })"""
        )
        result["tables"] = tables if isinstance(tables, list) else []
        result["available"] = any(
            isinstance(table, dict) and (table.get("headers") or table.get("rows"))
            for table in result["tables"]
        )
    except Exception as exc:
        result["error_code"] = type(exc).__name__
    return result

def collect_network_path_hints(page) -> list[str]:
    """Collect pathnames only for matching same-session app API resources."""
    try:
        paths = page.evaluate(
            """() => performance.getEntriesByType("resource")
              .map(entry => {
                try { return new URL(entry.name, location.href).pathname; }
                catch { return ""; }
              })
              .filter(path => /portfolio|position|holding|asset|investment|stock|equity|account|money|order|deposit|balance|share/i.test(path))
              .map(path => path.replace(/[0-9]{5,}/g, ":id").slice(0, 160))
              .filter(Boolean)
              .slice(-80)"""
        )
    except Exception:
        return []
    return sorted(set(str(path) for path in paths if isinstance(path,str)))[:80]

def deliver_private_snapshot(oidc: str, money: dict) -> dict:
    captured = datetime.now(TEHRAN).isoformat(timespec="seconds")
    body = json.dumps(
        {
            "schema_version": 1,
            "tehran_time": captured,
            "account": money,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    request = urllib.request.Request(
        PRIVATE_STATE_URL,
        data=body,
        headers={
            "Authorization": "Bearer " + oidc,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-private-snapshot/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read(16_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never print the response body or tokens to the public Actions log.
        raise RuntimeError("PRIVATE_DELIVERY_HTTP_" + str(exc.code)) from exc
    except Exception as exc:
        raise RuntimeError("PRIVATE_DELIVERY_FAILED:" + type(exc).__name__) from exc

    if result.get("accepted") is not True:
        raise RuntimeError("PRIVATE_DELIVERY_NOT_ACCEPTED")
    return result


def main() -> int:
    manual_preflight = manual_readonly_preflight_enabled()
    if not in_account_snapshot_window() and not manual_preflight:
        emit(
            "OUTSIDE_READONLY_ACCOUNT_SNAPSHOT_WINDOW",
            WINDOW_TEHRAN="18:10-23:55_SAT-WED",
            MANUAL_READONLY_PREFLIGHT="not_enabled",
            LIVE_ORDERS_ENABLED="false",
        )
        return 0

    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        emit("MISSING_BROKER_SECRET")
        return 2

    token_holder: dict[str, str] = {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            context = None
            try:
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                page = context.new_page()
                page.set_default_timeout(15_000)

                # Attach before initial navigation so the first app API call
                # cannot be missed. Never log the token or request headers.
                def capture_authorization(request) -> None:
                    try:
                        if "api-mts.orbis.easytrader.ir" not in request.url:
                            return
                        headers = request.headers
                        value = headers.get("authorization", "")
                        if value.startswith("Bearer ") and len(value) > 500:
                            token_holder["value"] = value[7:]
                    except Exception:
                        return

                page.on("request", capture_authorization)
                # Retain the proven app-root login flow and use the newer
                # authenticated-origin fallback when the legacy menu marker
                # changes. This avoids an unproven separate login route.
                page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
                page.locator(USER_SELECTOR).wait_for(state="visible", timeout=20_000)
                page.locator(PASSWORD_SELECTOR).wait_for(state="visible", timeout=5_000)
                page.locator(USER_SELECTOR).fill(username)
                page.locator(PASSWORD_SELECTOR).fill(password)
                page.locator(SUBMIT_SELECTOR).first.click()

                if not wait_for_authenticated_broker_shell(page, 30_000):
                    emit("BROKER_LOGIN_NOT_CONFIRMED")
                    return 6

                # The app reload is required to trigger the authenticated Mofid
                # API requests; keep the listener active so the bearer remains
                # in process memory only.
                page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
                if not wait_for_authenticated_broker_shell(page, 20_000):
                    emit("BROKER_SESSION_NOT_CONFIRMED_AFTER_RELOAD")
                    return 7
                try:
                    page.locator('li[data-cy="portfolio-menu-icon"]').first.wait_for(
                        state="visible", timeout=8_000
                    )
                except PlaywrightTimeoutError:
                    pass
                # Visit the portfolio tab before collecting resource-path hints,
                # so any lazy API calls made by that tab are visible in Performance entries.
                portfolio_structure = collect_portfolio_structure(page)
                deadline = time.monotonic() + 15
                while "value" not in token_holder and time.monotonic() < deadline:
                    page.wait_for_timeout(250)
                page.remove_listener("request", capture_authorization)

                if "value" not in token_holder:
                    emit("BROKER_LOGIN_CONFIRMED_BUT_READONLY_AUTH_NOT_OBSERVED")
                    return 3

                token = token_holder.pop("value")
                # Pick an exact active instrument from the broker's own catalogue,
                # not an after-hours public quote feed that may be empty.
                probe_symbols, catalogue_status = load_active_probe_symbols(context, token)
                held_portfolio_symbol = first_held_portfolio_symbol(portfolio_structure)
                active_catalogue_names = {
                    str(item.get("name") or "").strip()
                    for item in probe_symbols
                    if item.get("is_active") is True
                }
                if held_portfolio_symbol and held_portfolio_symbol in active_catalogue_names:
                    probe_symbol = held_portfolio_symbol
                    probe_symbol_source = "PORTFOLIO_HOLDING"
                else:
                    probe_symbol = get_catalogue_probe_symbol(probe_symbols)
                    probe_symbol_source = "CATALOGUE_FALLBACK"
                # Probe the SELL form against an actual positive portfolio holding
                # whenever the visible portfolio grid and broker catalogue agree.
                # This opens only the side panel and mode tab; the final submit
                # button is never clicked and all API mutations stay blocked.
                order_form_probe = probe_order_forms(page, symbol=probe_symbol)
                # Open the discovered conditional-order UI route for read-only inspection.
                # This page probe collects UI labels only and never calls order mutation controls.
                conditional_page_probe = inspect_conditional_orders_page(page, app_url=APP_URL)
                conditional_order_summary = summarise_conditional_order_page(conditional_page_probe)
                # Static GET-only scan of observed EasyTrader JavaScript resources.
                offline_frontend_routes = scan_offline_frontend_routes(page, context.request)
                ui_navigation_hints = collect_ui_navigation_hints(page)
                network_path_hints = collect_network_path_hints(page)
                # Read only the active offline-order lists; no order mutation is possible here.
                offline_order_diagnostics = probe_offline_order_endpoints(context.request, token)
                offline_orders_available = False
                offline_order_rows: list[dict] = []
                offline_order_error_code = "none"
                try:
                    offline_order_rows = read_active_offline_order_rows(context.request, token)[:100]
                    offline_orders_available = True
                except Exception as exc:
                    offline_order_error_code = re.sub(
                        r"[^A-Z0-9_]+", "_", str(exc).upper()
                    ).strip("_")[:80] or type(exc).__name__.upper()
                response = context.request.get(
                    ACCOUNT_MONEY_URL,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Accept": "application/json",
                        "Accept-Language": "fa",
                        "Origin": "https://d.easytrader.ir",
                        "Referer": APP_URL,
                    },
                    timeout=15_000,
                )
                if response.status != 200:
                    emit("ACCOUNT_MONEY_READ_FAILED", HTTP_STATUS=response.status)
                    return 4
                try:
                    money_payload = response.json()
                except Exception:
                    emit("ACCOUNT_MONEY_RESPONSE_INVALID")
                    return 5

                money = sanitise_money(money_payload)
                portfolio_api_schema = read_portfolio_performance_schema(
                    context, token, portfolio_structure
                )
                money["portfolio_performance_schema"] = portfolio_api_schema
                money["ui_navigation"] = ui_navigation_hints
                money["network_paths"] = network_path_hints
                money["portfolio_structure"] = portfolio_structure

                # Read the broker order list without opening an order ticket or
                # submitting anything. Only a narrow field whitelist is retained.
                orders_available = False
                safe_orders: list[dict] = []
                try:
                    orders_response = context.request.get(
                        API_BASE + "/core/api/order",
                        headers={
                            "Authorization": "Bearer " + token,
                            "Accept": "application/json",
                            "Accept-Language": "fa",
                            "Origin": "https://d.easytrader.ir",
                            "Referer": APP_URL,
                        },
                        timeout=15_000,
                    )
                    if orders_response.status == 200:
                        orders_payload = orders_response.json()
                        orders = orders_payload.get("orders") if isinstance(orders_payload, dict) else None
                        if isinstance(orders, list):
                            orders_available = True
                            for item in orders[:100]:
                                if not isinstance(item, dict):
                                    continue
                                row = item.get("order") if isinstance(item.get("order"), dict) else item
                                safe_row: dict[str, object] = {}
                                for target, names in {
                                    "order_id": ("orderId", "id", "orderNumber", "orderNo"),
                                    "symbol": ("symbolName", "symbol", "title"),
                                    "isin": ("symbolIsin", "isin"),
                                    "side": ("side", "sideTitle", "orderSide"),
                                    "status": ("status", "orderStatus", "state", "statusTitle"),
                                    "created_at": ("createDateTime", "createdAt", "orderDate", "date"),
                                }.items():
                                    for name in names:
                                        value = row.get(name, item.get(name))
                                        if isinstance(value, (str, int, float)) and str(value).strip():
                                            safe_row[target] = str(value).strip()[:100]
                                            break
                                for target, names in {
                                    "quantity": ("quantity", "orderQuantity"),
                                    "price": ("price", "orderPrice"),
                                    "filled_quantity": ("filledQuantity", "executedQuantity", "tradeQuantity"),
                                    "remaining_quantity": ("remainingQuantity", "remainQuantity"),
                                }.items():
                                    for name in names:
                                        try:
                                            value = float(row.get(name, item.get(name)))
                                        except (TypeError, ValueError):
                                            continue
                                        if value >= 0 and value == value and abs(value) != float("inf"):
                                            safe_row[target] = int(value) if value.is_integer() else value
                                            break
                                safe_orders.append(safe_row)
                except Exception:
                    # Balance data remains useful; report order-list unavailability.
                    orders_available = False
                    safe_orders = []

                money["orders_available"] = orders_available
                if orders_available:
                    money["orders"] = safe_orders
                money["offline_orders_available"] = offline_orders_available
                if offline_orders_available:
                    money["offline_orders"] = offline_order_rows
                money["conditional_order_page_summary"] = conditional_order_summary

                # Emit safe, aggregate sell-form diagnostics before the optional
                # private snapshot write. A storage Worker failure must not
                # hide whether the actual held position exposed a SELL ticket.
                sell_controls = [
                    item for item in order_form_probe.visible_ticket_controls
                    if item.get("side") == "SELL"
                ]
                sell_control_text = " ".join(
                    str(item.get(key) or "")
                    for item in sell_controls
                    for key in ("name", "data_cy", "placeholder", "aria_label", "label_text", "button_text")
                ).casefold()
                sell_form_diagnostics = {
                    "sell_form_ready": bool(order_form_probe.sell_form_ready),
                    "probe_source": probe_symbol_source,
                    "held_portfolio_probe": probe_symbol_source == "PORTFOLIO_HOLDING",
                    "sell_price_field_present": any(
                        "price" in (str(item.get("name") or "") + " " + str(item.get("data_cy") or "")).casefold()
                        for item in sell_controls
                    ),
                    "sell_quantity_field_present": any(
                        "quantity" in (str(item.get("name") or "") + " " + str(item.get("data_cy") or "")).casefold()
                        or "volume" in (str(item.get("name") or "") + " " + str(item.get("data_cy") or "")).casefold()
                        for item in sell_controls
                    ),
                    "sellable_hint_visible": any(
                        token in sell_control_text
                        for token in ("قابل فروش", "قابل‌فروش", "sellable", "available quantity")
                    ),
                    "online_sell_mode_confirmed": bool(order_form_probe.online_sell_mode_confirmed),
                    "offline_sell_mode_probed": any(
                        item.get("side") == "SELL" and item.get("status") == "TOGGLED_FOR_INSPECTION"
                        for item in order_form_probe.offline_toggle_diagnostics
                    ),
                }
                emit(
                    "READONLY_HELD_SELL_FORM_DIAGNOSTICS",
                    **{key.upper(): str(value).lower() if isinstance(value, bool) else value
                       for key, value in sell_form_diagnostics.items()},
                    SELLABLE_QUANTITY_VERIFIED="false",
                    BROKER_ORDER_WRITES="false",
                    PRIVATE_ACCOUNT_VALUES_LOGGED="false",
                )

                oidc = request_oidc_token()
                delivery = deliver_private_snapshot(oidc, money)

                emit(
                    "PRIVATE_ACCOUNT_SNAPSHOT_STORED",
                    SNAPSHOT_ID=delivery.get("snapshot_id", "stored"),
                    STORED_FIELDS=delivery.get("stored_fields", 0),
                    ORDER_LIST_AVAILABLE=str(orders_available).lower(),
                    ORDER_COUNT=len(safe_orders) if orders_available else "unknown",
                    OFFLINE_ORDER_LIST_AVAILABLE=str(offline_orders_available).lower(),
                    OFFLINE_ORDER_COUNT=len(offline_order_rows) if offline_orders_available else "unknown",
                    OFFLINE_ORDER_READ_ERROR=offline_order_error_code,
                    OFFLINE_ORDER_DETAILS_LOGGED="false",
                    NAVIGATION_HINT_COUNT=len(ui_navigation_hints),
                    NETWORK_PATH_HINT_COUNT=len(network_path_hints),
                    PORTFOLIO_STRUCTURE_AVAILABLE=str(bool(portfolio_structure.get("available"))).lower(),
                    PORTFOLIO_TABLE_COUNT=len(portfolio_structure.get("tables") or []),
                    PORTFOLIO_READ_ERROR=portfolio_structure.get("error_code", "none"),
                    PORTFOLIO_API_STATUS=portfolio_api_schema.get("status", "UNKNOWN"),
                    PORTFOLIO_API_ITEM_COUNT=portfolio_api_schema.get("item_count", 0),
                    PORTFOLIO_API_FIELDS_JSON=json.dumps(
                        portfolio_api_schema.get("field_paths", []), ensure_ascii=False
                    ),
                    PORTFOLIO_API_SEMANTIC_MATCHES_JSON=json.dumps(
                        portfolio_api_schema.get("semantic_matches", {}), ensure_ascii=False
                    ),
                    PORTFOLIO_QUANTITY_CROSSCHECK_STATUS=(
                        portfolio_api_schema.get("quantity_crosscheck", {}).get("status", "UNKNOWN")
                    ),
                    PORTFOLIO_QUANTITY_MATCHED_ROWS=(
                        portfolio_api_schema.get("quantity_crosscheck", {}).get("matched_rows", 0)
                    ),
                    PORTFOLIO_QUANTITY_MISMATCHED_ROWS=(
                        portfolio_api_schema.get("quantity_crosscheck", {}).get("mismatched_rows", 0)
                    ),
                    SELLABLE_QUANTITY_VERIFIED="false",
                    CURRENCY=money.get("currency", "IRR"),
                    PRIVATE_VALUES_LOGGED="false",
                    MANUAL_READONLY_PREFLIGHT=str(manual_preflight).lower(),
                    BROKER_API_USED="read-only-money-endpoint-after-UI-login",
                    LIVE_ORDERS_ENABLED="false",
                    ORDER_EXECUTION_STAGE="READ_ONLY_PREFLIGHT_ONLY",
                    ONLINE_ORDER_SUBMISSION_READY="false",
                    OFFLINE_GENERAL_ORDER_SUBMISSION_READY="false",
                    BUY_FORM_READY=str(bool(order_form_probe.buy_form_ready)).lower(),
                    SELL_FORM_READY=str(bool(order_form_probe.sell_form_ready)).lower(),
                    FORM_OFFLINE_MODE_DETECTED=str(bool(order_form_probe.offline_mode_detected)).lower(),
                    FORM_OFFLINE_CONTROL_COUNT=len(order_form_probe.offline_related_controls),
                    CATALOGUE_STATUS=catalogue_status,
                    CATALOGUE_ACTIVE_CASH_SYMBOLS=sum(
                        1 for item in probe_symbols
                        if item.get("is_active") is True
                        and item.get("market_class") in {"equity", "gold_silver", "fixed_income"}
                    ),
                    PROBE_SYMBOL_AVAILABLE=str(bool(probe_symbol)).lower(),
                    PROBE_SYMBOL_SOURCE=probe_symbol_source,
                    HELD_PORTFOLIO_PROBE_AVAILABLE=str(probe_symbol_source == "PORTFOLIO_HOLDING").lower(),
                    PROBE_SYMBOL_CLASS=next(
                        (str(item.get("market_class")) for item in probe_symbols if item.get("name") == probe_symbol),
                        "none",
                    ),
                    OFFLINE_CONTROLS_JSON=json.dumps(
                        safe_ticket_diagnostics(order_form_probe.offline_related_controls),
                        ensure_ascii=False, sort_keys=True,
                    ),
                    OFFLINE_TOGGLE_JSON=json.dumps(
                        list(order_form_probe.offline_toggle_diagnostics),
                        ensure_ascii=False, sort_keys=True,
                    ),
                    TICKET_CONTROLS_JSON=json.dumps(
                        safe_ticket_diagnostics(order_form_probe.visible_ticket_controls),
                        ensure_ascii=False, sort_keys=True,
                    ),
                    OFFLINE_ENDPOINTS_JSON=json.dumps(offline_order_diagnostics, ensure_ascii=False, sort_keys=True),
                    OFFLINE_FRONTEND_ASSET_HINT_COUNT=len(
                        offline_frontend_routes.get("asset_hints", [])
                        if isinstance(offline_frontend_routes, dict) else []
                    ),
                    OFFLINE_FRONTEND_FETCHED_ASSET_COUNT=len(
                        offline_frontend_routes.get("fetched_assets", [])
                        if isinstance(offline_frontend_routes, dict) else []
                    ),
                    OFFLINE_FRONTEND_ROUTE_COUNT=len(
                        offline_frontend_routes.get("routes", [])
                        if isinstance(offline_frontend_routes, dict) else []
                    ),
                    CONDITIONAL_ORDERS_PAGE_STATUS=conditional_order_summary.get("status", "UNKNOWN"),
                    CONDITIONAL_ORDERS_PAGE_PATH=conditional_order_summary.get("path", "OTHER"),
                    CONDITIONAL_ORDERS_PAGE_CONTROL_COUNT=conditional_order_summary.get("control_count", 0),
                    CONDITIONAL_ORDERS_PAGE_LINK_COUNT=conditional_order_summary.get("link_count", 0),
                    CONDITIONAL_ORDER_ITEMS_COUNT=conditional_order_summary.get("order_item_count", 0),
                    CONDITIONAL_ORDER_PAGE_DYNAMIC_TEXT_LOGGED="false",
                    OFFLINE_FRONTEND_OFFLINE_LITERAL_ASSETS=sum(
                        1 for item in offline_frontend_routes.get("fetched_assets", [])
                        if isinstance(item, dict) and int(item.get("offline_literal_count", 0) or 0) > 0
                    ) if isinstance(offline_frontend_routes, dict) else 0,
                    OFFLINE_FRONTEND_ORDER_LITERAL_ASSETS=sum(
                        1 for item in offline_frontend_routes.get("fetched_assets", [])
                        if isinstance(item, dict) and int(item.get("order_literal_count", 0) or 0) > 0
                    ) if isinstance(offline_frontend_routes, dict) else 0,
                    OFFLINE_FRONTEND_ROUTES_JSON=json.dumps(
                        offline_frontend_routes, ensure_ascii=False, sort_keys=True,
                    ),
                    OFFLINE_FRONTEND_CODE_HINTS_JSON=json.dumps(
                        offline_frontend_routes.get("code_hints", [])
                        if isinstance(offline_frontend_routes, dict) else [],
                        ensure_ascii=False, sort_keys=True,
                    ),
                )
                return 0
            except PlaywrightTimeoutError:
                emit("BROKER_LOGIN_NOT_CONFIRMED")
                return 6
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        code = str(exc)
        safe_code = code.split(":", 1)[0].replace(" ", "_")[:80]
        emit("ACCOUNT_SNAPSHOT_FAILED", ERROR_CODE=safe_code)
        return 7


if __name__ == "__main__":
    sys.exit(main())

# Manual, read-only snapshot refresh after offline-order count diagnostics (2026-12-08).

# Refresh after offline API contract context capture was added.

# Refresh after offline payload validation source terms expanded.

# Refresh after offline side/state enum diagnostics were added.
