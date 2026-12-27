"""Continuous Tehran-session supervisor.

Keeps one disposable browser session open and monitors market-wide capital
rotation using fresh TSETMC market-watch data plus current-day per-instrument
real/legal flow snapshots. It reads private broker state only for preflight
diagnostics and never submits a broker order.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .order_form_probe import get_catalogue_probe_symbol, get_top_market_symbol, probe_order_forms
from .ui_order_reconciliation import OrderBookInspectionError, inspect_visible_order_book
from .broker_market_feed import (\n    BrokerMarketFeedError,\n    ingest_quote_batch,\n    verify_quote_batch_without_write,\n)
from .schema_diagnostics import summarise_field_names
from .market_sessions import classify_instrument, in_runner_window, market_state, runner_window
from .live_opportunities import LiveOpportunityEngine
from .native_quote_signals import DEFAULT_NATIVE_POLICIES, qualify_native_quote_candidates
from .market_data import (
    MarketDataUnavailable,
    fetch_client_type_snapshots,
    fetch_market_watch,
)
from .smart_money import (
    CapitalRotationTracker,
    SmartMoneyTracker,
    build_market_flow_report,
    build_sustained_flow_watchlist,
    market_watch_freshness,
    select_flow_universe,
)
from .market_routing import (
    map_smart_money_observations,
    map_tsetmc_universe_to_broker,
    select_broker_native_quote_universe,
)
from .account_snapshot import collect_portfolio_structure
from .broker_portfolio_probe import verify_portfolio_asset_crosscheck
from .portfolio_watch import build_portfolio_watch_universe

TEHRAN = ZoneInfo("Asia/Tehran")
APP_URL = "https://d.easytrader.ir/"
MONITOR_HEALTH_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev/health"
POLL_SECONDS = 60

USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
SUBMIT_SELECTOR = "#primary_form button"
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'
CLOCK_SELECTOR = "#easy-clock-id"


def emit(result: str, **fields: object) -> None:
    print("RESULT=" + result)
    for key, value in fields.items():
        print(f"{key}={value}")



def save_capital_flow_snapshot(
    *,
    observed_at: datetime,
    freshness: dict,
    flow_report: dict,
    rotation: dict,
    sample: dict,
    watchlist: dict,
) -> bool:
    """Append only market-wide/class aggregates; never write private account data."""
    path = Path(os.environ.get(
        "CAPITAL_FLOW_REPORT_PATH",
        "reports/capital-flow-session.jsonl",
    ))
    payload = {
        "observed_at_tehran": observed_at.isoformat(timespec="seconds"),
        "freshness": {
            "status": freshness.get("status"),
            "latest_event_time": freshness.get("latest_event_time"),
            "age_seconds": freshness.get("age_seconds"),
        },
        "sample": sample,
        "flow_join_coverage_pct": flow_report.get("flow_join_coverage_pct"),
        "eligible_instruments": flow_report.get("eligible_instruments"),
        "accumulation_watch": flow_report.get("accumulation_count"),
        "distribution_warning": flow_report.get("distribution_count"),
        "market_flow_state": rotation.get("market_flow_state"),
        "leading_sustained_inflow_class": rotation.get("leading_sustained_inflow_class"),
        "leading_sustained_outflow_class": rotation.get("leading_sustained_outflow_class"),
        "asset_rotation": rotation.get("asset_rotation", []),
        "buy_watch": watchlist.get("buy_watch", [])[:10],
        "distribution_watch": watchlist.get("distribution_watch", [])[:10],
        "broker_orders_submitted": False,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        return True
    except OSError:
        return False

def now_tehran() -> datetime:
    return datetime.now(TEHRAN)


def in_session_window(now: datetime) -> bool:
    return in_runner_window(now)


def attach_public_market_network_probe(page, auth_state: dict) -> set[str]:
    """Observe public market endpoints and keep a short-lived bearer only in memory."""
    discovered: set[str] = set()

    def on_request(request) -> None:
        try:
            parsed = urllib.parse.urlsplit(request.url)
            host = (parsed.hostname or "").lower()
            path = parsed.path[:180]
            path_lower = path.lower()
            if host == "api-mts.orbis.easytrader.ir" and (
                path_lower.startswith("/symbols/api/")
                or path_lower.startswith("/easy/api/market-live/")
                or path_lower == "/easy/api/marketwatch"
            ):
                authorization = request.headers.get("authorization", "")
                if authorization.lower().startswith("bearer "):
                    token = authorization.split(" ", 1)[1].strip()
                    if len(token) >= 64:
                        auth_state["bearer_token"] = token
            if host not in {
                "api-mts.orbis.easytrader.ir",
                "d.easytrader.ir",
                "api.easytrader.ir",
            }:
                return
            if any(word in path_lower for word in ("market", "watch", "quote", "ticker", "index", "instrument")):
                if any(word in path_lower for word in ("account", "money", "portfolio", "order", "holding", "position")):
                    return
                discovered.add(host + path)
        except Exception:
            return

    def on_response(response) -> None:
        try:
            parsed = urllib.parse.urlsplit(response.url)
            host = (parsed.hostname or "").lower()
            path = parsed.path[:180]
            path_lower = path.lower()
            if host not in {
                "api-mts.orbis.easytrader.ir",
                "d.easytrader.ir",
                "api.easytrader.ir",
            }:
                return
            if any(word in path_lower for word in ("market", "watch", "quote", "ticker", "index", "instrument")):
                if any(word in path_lower for word in ("account", "money", "portfolio", "order", "holding", "position")):
                    return
                discovered.add(host + path)
        except Exception:
            return

    page.on("request", on_request)
    page.on("response", on_response)
    return discovered


def easytrader_read_headers(bearer_token: str, *, with_body: bool = False) -> dict:
    headers = {
        "authorization": "Bearer " + bearer_token,
        "accept": "application/json, text/plain, */*",
        "accept-language": "fa",
        "origin": "https://d.easytrader.ir",
        "referer": "https://d.easytrader.ir/",
    }
    if with_body:
        headers["content-type"] = "application/json"
    return headers


def load_easytrader_symbol_universe(context, bearer_token: str) -> tuple[list[dict], str]:
    """Read the public symbol catalogue through the authenticated browser context."""
    try:
        response = context.request.post(
            "https://api-mts.orbis.easytrader.ir/symbols/api/symbols/all",
            data=json.dumps({"hash": "null"}),
            headers=easytrader_read_headers(bearer_token, with_body=True),
            timeout=10_000,
        )
        if response.status != 200:
            return [], "SYMBOLS_HTTP_" + str(response.status)
        payload = response.json()
        rows = payload.get("symbols") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return [], "SYMBOLS_SCHEMA_INVALID"
        symbols = []
        seen = set()
        source_field_names = summarise_field_names(rows)
        for row in rows:
            if not isinstance(row, dict):
                continue
            isin = str(row.get("symbolIsin") or "").strip()
            if not isin or isin in seen:
                continue
            seen.add(isin)
            name = str(row.get("symbolName") or row.get("symbolTitle") or isin)[:60]
            metadata_parts = []
            for key in (
                "marketName", "marketType", "boardName", "symbolType",
                "instrumentType", "groupName", "category", "industryName",
            ):
                value = row.get(key)
                if isinstance(value, (str, int, float)) and str(value).strip():
                    metadata_parts.append(str(value).strip()[:80])
            metadata = " ".join(metadata_parts)[:500]
            symbol_item = {
                "isin": isin,
                "name": name,
                "market_metadata": metadata,
                "market_class": classify_instrument(name, metadata),
                "is_active": row.get("isActive") is True,
            }
            if not symbols:
                symbol_item["_catalogue_field_names"] = source_field_names
            symbols.append(symbol_item)
        return symbols, "OK"
    except Exception as exc:
        return [], "SYMBOLS_" + type(exc).__name__


def _safe_quote_integer(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        return None
    return int(number)


def fetch_easytrader_quote_batch(
    context,
    bearer_token: str,
    symbols: list[dict],
    *,
    include_zero_turnover: bool = False,
) -> dict:
    """Read a quote batch; never calls money, portfolio or order APIs."""
    if not symbols:
        return {"status": "NO_SYMBOLS", "quote_rows": 0, "top_movers": [], "observations": []}
    try:
        response = context.request.post(
            "https://api-mts.orbis.easytrader.ir/symbols/api/marketdata/v2",
            data=json.dumps([item["isin"] for item in symbols]),
            headers=easytrader_read_headers(bearer_token, with_body=True),
            timeout=10_000,
        )
        if response.status != 200:
            return {"status": "QUOTES_HTTP_" + str(response.status), "quote_rows": 0, "top_movers": [], "observations": []}
        payload = response.json()
        rows = payload if isinstance(payload, list) else (
            payload.get("marketData") if isinstance(payload, dict) else []
        )
        if not isinstance(rows, list):
            return {"status": "QUOTES_SCHEMA_INVALID", "quote_rows": 0, "top_movers": [], "observations": [], "quote_field_names": []}
        quote_field_names = summarise_field_names(rows)
        names = {item["isin"]: item["name"] for item in symbols}
        classes = {item["isin"]: item.get("market_class", "instrument_specific") for item in symbols}
        tsetmc_codes = {item["isin"]: item.get("tsetmc_ins_code") for item in symbols}
        tsetmc_dates = {item["isin"]: item.get("tsetmc_event_date") for item in symbols}
        tsetmc_times = {item["isin"]: item.get("tsetmc_event_time") for item in symbols}
        market_watch_ages = {item["isin"]: item.get("market_watch_age_seconds") for item in symbols}
        movers = []
        observations = []
        traded_rows = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            last = float(row.get("lastTradedPrice") or 0)
            close = float(row.get("closingPrice") or row.get("closePrice") or 0)
            traded_value = float(row.get("totalTradeValue") or 0)
            if traded_value > 0:
                traded_rows += 1
            if last <= 0 or close <= 0:
                continue
            change_pct = (last / close - 1.0) * 100.0
            isin = str(row.get("symbolIsin") or "")
            if isin not in names:
                continue
            symbol_name = names[isin]
            market_class = classes.get(isin, "instrument_specific")
            best_bid = float(row.get("bestBuyPrice") or row.get("bestBidPrice") or 0)
            best_ask = float(row.get("bestSellPrice") or row.get("bestAskPrice") or 0)
            traded_shares = float(
                row.get("totalNumberOfSharesTraded")
                or row.get("totalTradeVolume")
                or 0
            )
            if traded_value <= 0 or traded_shares <= 0:
                if not include_zero_turnover:
                    continue
            else:
                movers.append({
                    "symbol": symbol_name,
                    "market_class": market_class,
                    "change_pct": round(change_pct, 2),
                    "traded_value_rial": int(traded_value),
                })
            observations.append({
                "isin": isin,
                "symbol": symbol_name,
                "market_class": market_class,
                "tsetmc_ins_code": tsetmc_codes.get(isin),
                "tsetmc_event_date": tsetmc_dates.get(isin),
                "tsetmc_event_time": tsetmc_times.get(isin),
                "market_watch_age_seconds": market_watch_ages.get(isin),
                "last_price": last,
                "close_price": close,
                "traded_value_rial": traded_value,
                "traded_shares": traded_shares,
                "best_buy_price": best_bid,
                "best_sell_price": best_ask,
                # Broker-validated limits. None means not present/confirmed;
                # downstream order sizing must fail closed instead of guessing.
                "low_allowed_price": _safe_quote_integer(row.get("lowAllowedPrice")),
                "high_allowed_price": _safe_quote_integer(row.get("highAllowedPrice")),
                "min_valid_buy_volume": _safe_quote_integer(row.get("minValidBuyVolume")),
                "max_valid_buy_volume": _safe_quote_integer(row.get("maxValidBuyVolume")),
                "min_valid_sell_volume": _safe_quote_integer(row.get("minValidSellVolume")),
                "max_valid_sell_volume": _safe_quote_integer(row.get("maxValidSellVolume")),
                "price_tick_size": _safe_quote_integer(row.get("priceTickSize")),
                "min_daily_traded_price": _safe_quote_integer(row.get("minDailyTradedPrice")),
                "max_daily_traded_price": _safe_quote_integer(row.get("maxDailyTradedPrice")),
                "symbol_state": str(row.get("symbolState") or row.get("stateCode") or "")[:40],
                "buy_volume_limit_confirmed": _safe_quote_integer(row.get("maxValidBuyVolume")) is not None,
                "sell_volume_limit_confirmed": _safe_quote_integer(row.get("maxValidSellVolume")) is not None,
            })
        movers.sort(key=lambda item: (-item["change_pct"], -item["traded_value_rial"]))
        return {
            "status": "OK",
            "quote_rows": len(rows),
            "traded_rows": traded_rows,
            "positive_movers": sum(1 for item in movers if item["change_pct"] > 0),
            "top_movers": movers[:5],
            "observations": observations,
            "quote_field_names": quote_field_names,
        }
    except Exception as exc:
        return {"status": "QUOTES_" + type(exc).__name__, "quote_rows": 0, "top_movers": [], "observations": []}





def fetch_private_account_state(context, bearer_token: str) -> dict:
    """Read cash, broker holdings and open orders into process memory only.

    The holding quantity field 'asset' is retained for comparison with the
    visible portfolio grid, but is not assumed to be sellable quantity until
    the UI schema has been validated. No values are returned to workflow logs.
    """
    headers = easytrader_read_headers(bearer_token)

    def get_json(path: str) -> tuple[bool, object]:
        try:
            response = context.request.get(
                "https://api-mts.orbis.easytrader.ir" + path,
                headers=headers,
                timeout=10_000,
            )
            if response.status != 200:
                return False, None
            return True, response.json()
        except Exception:
            return False, None

    money_ok, money_payload = get_json("/easy/api/money")
    performance_ok, performance_payload = get_json("/assetmodule/api/performance")
    orders_ok, orders_payload = get_json("/core/api/order")

    money = money_payload if money_ok and isinstance(money_payload, dict) else {}
    performance_rows = (
        performance_payload.get("items")
        if performance_ok and isinstance(performance_payload, dict)
        else None
    )
    order_rows = (
        orders_payload.get("orders")
        if orders_ok and isinstance(orders_payload, dict)
        else None
    )
    performance_rows = performance_rows if isinstance(performance_rows, list) else []
    order_rows = order_rows if isinstance(order_rows, list) else []
    return {
        "money": money,
        "performance_rows": performance_rows,
        "orders": order_rows,
        "money_available": bool(money),
        "performance_available": bool(performance_rows),
        "orders_available": orders_ok and isinstance(order_rows, list),
        "asset_field_present": bool(
            performance_rows
            and isinstance(performance_rows[0], dict)
            and "asset" in performance_rows[0]
        ),
    }


def portfolio_structure_summary(structure: dict) -> dict:
    """Return only non-sensitive table headers and shape diagnostics."""
    tables = structure.get("tables") if isinstance(structure, dict) else []
    tables = tables if isinstance(tables, list) else []
    headers = []
    row_count = 0
    for table in tables:
        if not isinstance(table, dict):
            continue
        row_count += int(table.get("row_count") or len(table.get("rows") or []))
        for header in table.get("headers") or []:
            text = str(header).strip()[:80]
            if text and text not in headers:
                headers.append(text)
    return {
        "available": bool(structure.get("available")),
        "table_count": len(tables),
        "row_count": row_count,
        "headers": headers[:30],
    }


def inspect_public_market_surface(page, network_paths: set[str]) -> dict:
    """Inspect only visible market navigation and table metadata, never quote values."""
    try:
        dom = page.evaluate(
            """() => {
              const visible = element => {
                const rect = element.getBoundingClientRect();
                const style = window.getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                  style.display !== "none" && style.visibility !== "hidden";
              };
              const nav = [...document.querySelectorAll(
                'button, a, [role="tab"], [role="menuitem"], [data-cy*="market"], [data-cy*="watch"]'
              )].filter(visible).map(element => {
                const dataCy = String(element.getAttribute("data-cy") || "");
                // Never include account/profile popovers or personal names in public Actions logs.
                if (/popover|account|profile|user/i.test(dataCy)) return null;
                const label = [
                  element.getAttribute("aria-label"),
                  element.getAttribute("title"),
                  element.innerText
                ].filter(Boolean).join(" ").replace(/\\s+/g, " ").trim().slice(0, 70);
                return {
                  tag: String(element.tagName || "").toLowerCase(),
                  role: String(element.getAttribute("role") || "").slice(0, 24),
                  data_cy: String(element.getAttribute("data-cy") || "").slice(0, 80),
                  label
                };
              }).filter(item => item && /بازار|دیده.?بان|نماد|market|watch|ticker|stock/i.test(
                [item.data_cy, item.label].join(" ")
              )).slice(0, 40);

              const grids = [...document.querySelectorAll("table, [role='grid'], .ag-root")]
                .filter(visible).slice(0, 12).map(root => {
                  const headers = [
                    ...root.querySelectorAll("thead th"),
                    ...root.querySelectorAll('[role="columnheader"]'),
                    ...root.querySelectorAll(".ag-header-cell-text")
                  ].map(node =>
                    (node.innerText || node.textContent || "")
                      .replace(/\\s+/g, " ").trim().slice(0, 60)
                  ).filter(Boolean).slice(0, 25);
                  const rows = root.querySelectorAll(
                    "tbody tr, [role='row'], .ag-row"
                  ).length;
                  return {
                    tag: String(root.tagName || "").toLowerCase(),
                    id: String(root.id || "").slice(0, 80),
                    data_cy: String(root.getAttribute("data-cy") || "").slice(0, 80),
                    class_name: String(typeof root.className === "string" ? root.className : "").slice(0, 100),
                    headers,
                    visible_row_count: rows
                  };
                });
              return {
                page_path: location.pathname.slice(0, 120),
                title: document.title.slice(0, 100),
                navigation: nav,
                grids
              };
            }"""
        )
    except Exception as exc:
        dom = {"inspection_error": type(exc).__name__}
    return {
        "dom": dom if isinstance(dom, dict) else {},
        "public_market_network_paths": sorted(network_paths)[:50],
    }


def read_public_market_monitor_status() -> str:
    """Read only the latest scheduled Worker status; never trigger a second fetch."""
    request = urllib.request.Request(
        MONITOR_HEALTH_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-market-session-supervisor/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read(64_000).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return "HEALTH_UNAVAILABLE"

    run = payload.get("last_run") or {}
    if payload.get("service") != "mofid-equity-shadow":
        return "INVALID_MONITOR_SERVICE"
    return str(run.get("status") or "NO_SNAPSHOT_YET")


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    now = now_tehran()
    active_window = runner_window(now)
    if active_window is None:
        emit("OUTSIDE_MARKET_RUNNER_WINDOWS", TEHRAN_TIME=now.isoformat(timespec="seconds"))
        return 0
    window_start, window_end, window_name = active_window
    emit("MARKET_RUNNER_WINDOW_SELECTED", WINDOW=window_name, START=window_start, END=window_end)
    if not username or not password:
        emit("MISSING_SECRET")
        return 2

    polls = 0
    try:
        max_polls = max(0, int(os.environ.get("MOFID_SESSION_MAX_POLLS", "0") or "0"))
    except (TypeError, ValueError):
        emit("INVALID_SESSION_MAX_POLLS")
        return 2
    last_monitor_status = "NOT_STARTED"
    market_auth_state: dict = {}
    api_symbol_universe: list[dict] = []
    broker_quote_universe: list[dict] = []
    broker_quote_cursor = 0
    broker_quote_universe_updated_at = 0.0
    broker_quote_universe_source = "NONE"
    broker_quote_schema_logged = False
    broker_feed_diagnostic_completed = False
    opportunity_engine = LiveOpportunityEngine(max_quote_age_seconds=240)
    # This engine consumes Mofid quotes independently of TSETMC identity.
    native_quote_engine = LiveOpportunityEngine(max_quote_age_seconds=240)
    portfolio_watch_symbols: list[dict] = []
    portfolio_watch_status = "BLOCKED_ACCOUNT_NOT_READY"
    smart_money_tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
    capital_rotation_tracker = CapitalRotationTracker(history_size=3, min_confirmations=2)
    last_smart_money_status = "NOT_STARTED"
    api_token_warning_emitted = False
    order_form_probe_done = False
    order_form_probe_attempts = 0
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                page = context.new_page()
                page.set_default_timeout(15_000)
                public_market_paths = attach_public_market_network_probe(page, market_auth_state)
                try:
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
                    page.locator(USER_SELECTOR).wait_for(state="visible", timeout=20_000)
                    page.locator(PASSWORD_SELECTOR).wait_for(state="visible", timeout=5_000)
                    page.locator(USER_SELECTOR).fill(username)
                    page.locator(PASSWORD_SELECTOR).fill(password)
                    page.locator(SUBMIT_SELECTOR).first.click()
                    page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=30_000)
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
                    page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=20_000)
                    page.locator(CLOCK_SELECTOR).first.wait_for(state="visible", timeout=10_000)
                    page.wait_for_timeout(2_000)
                except PlaywrightTimeoutError:
                    emit("BROKER_LOGIN_NOT_CONFIRMED")
                    return 3

                market_surface = inspect_public_market_surface(page, public_market_paths)
                emit(
                    "BROKER_MARKET_SURFACE_DISCOVERED",
                    METADATA_JSON=json.dumps(market_surface, ensure_ascii=False, separators=(",", ":"))[:12_000],
                    PRIVATE_ACCOUNT_VALUES_CAPTURED="false",
                )
                # Read only public symbol catalogue/quotes using the same browser
                # session. The bearer is kept in process memory and never emitted,
                # written to D1, or persisted as an artifact.
                bearer_token = market_auth_state.get("bearer_token")
                if bearer_token:
                    api_symbol_universe, symbol_status = load_easytrader_symbol_universe(context, bearer_token)
                    if api_symbol_universe:
                        broker_quote_universe = select_broker_native_quote_universe(
                            api_symbol_universe, limit=300
                        )
                        broker_quote_cursor = 0
                        broker_quote_universe_updated_at = time.time()
                        broker_quote_universe_source = "MOFID_NATIVE_CATALOGUE"
                        emit(
                            "BROKER_NATIVE_QUOTE_UNIVERSE",
                            STATUS="READY" if len(broker_quote_universe) >= 50 else "INSUFFICIENT_ACTIVE_SYMBOLS",
                            SYMBOLS=len(broker_quote_universe),
                            SOURCE="MOFID_CATALOGUE_NO_TSETMC_CROSSWALK",
                            LIVE_ORDERS_ENABLED="false",
                        )
                    emit(
                        "BROKER_READONLY_SYMBOL_CATALOGUE",
                        STATUS=symbol_status,
                        SYMBOLS=len(api_symbol_universe),
MARKET_CLASSES_JSON=json.dumps({
                            key: sum(1 for item in api_symbol_universe if item.get("market_class") == key)
                            for key in sorted({item.get("market_class", "instrument_specific") for item in api_symbol_universe})
                        }, ensure_ascii=False, separators=(",", ":")),
                        CATALOGUE_FIELD_NAMES_JSON=json.dumps(
                            api_symbol_universe[0].get("_catalogue_field_names", []) if api_symbol_universe else [],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),

                        AUTH_TOKEN_PERSISTED="false",
                    )
                else:
                    symbol_status = "AUTH_TOKEN_NOT_OBSERVED"
                    emit("BROKER_READONLY_API_NOT_READY", STATUS=symbol_status)

                private_account_state: dict = {}
                portfolio_structure: dict = {}
                if bearer_token:
                    # Use the visible portfolio tab as a schema cross-check;
                    # values remain in RAM and only headers/counts are logged.
                    portfolio_structure = collect_portfolio_structure(page)
                    portfolio_summary = portfolio_structure_summary(portfolio_structure)
                    # Return to the ordinary market surface so the session
                    # supervisor can continue checking the broker clock.
                    try:
                        page.goto(APP_URL, wait_until="domcontentloaded", timeout=15_000)
                        page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=10_000)
                        page.locator(CLOCK_SELECTOR).first.wait_for(state="visible", timeout=5_000)
                    except Exception:
                        portfolio_summary["home_surface_restore"] = False
                    else:
                        portfolio_summary["home_surface_restore"] = True

                    # Inspect the visible order-book UI once per session. This
                    # is strictly read-only; only aggregate diagnostics are logged.
                    order_book_ui_result = None
                    if api_symbol_universe and portfolio_summary.get("home_surface_restore"):
                        try:
                            order_book_ui_result = inspect_visible_order_book(
                                page,
                                api_symbol_universe,
                            )
                            emit(
                                "ORDER_BOOK_UI_PROBE",
                                STATUS=order_book_ui_result.get("status", "UNKNOWN"),
                                ORDER_ROWS=order_book_ui_result.get("open_count", 0)
                                + order_book_ui_result.get("terminal_count", 0)
                                + order_book_ui_result.get("unknown_count", 0),
                                OPEN_ORDERS=order_book_ui_result.get("open_count", 0),
                                TERMINAL_ORDERS=order_book_ui_result.get("terminal_count", 0),
                                UNKNOWN_ROWS=order_book_ui_result.get("unknown_count", 0),
                                ORDER_VALUES_LOGGED="false",
                                FINAL_SUBMIT_CLICKED="false",
                                MODIFY_OR_CANCEL_CLICKED="false",
                            )
                        except OrderBookInspectionError as exc:
                            emit(
                                "ORDER_BOOK_UI_PROBE",
                                STATUS=str(exc)[:80] or "UNVERIFIED",
                                ORDER_VALUES_LOGGED="false",
                                FINAL_SUBMIT_CLICKED="false",
                                MODIFY_OR_CANCEL_CLICKED="false",
                            )
                        except Exception as exc:
                            emit(
                                "ORDER_BOOK_UI_PROBE",
                                STATUS="UI_" + type(exc).__name__,
                                ORDER_VALUES_LOGGED="false",
                                FINAL_SUBMIT_CLICKED="false",
                                MODIFY_OR_CANCEL_CLICKED="false",
                            )
                        finally:
                            try:
                                page.goto(APP_URL, wait_until="domcontentloaded", timeout=15_000)
                                page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=10_000)
                                page.locator(CLOCK_SELECTOR).first.wait_for(state="visible", timeout=5_000)
                            except Exception:
                                emit("ORDER_BOOK_UI_HOME_RESTORE", STATUS="FAILED")
                            else:
                                emit("ORDER_BOOK_UI_HOME_RESTORE", STATUS="OK")

                    private_account_state = fetch_private_account_state(context, bearer_token)
                    portfolio_quantity_crosscheck = verify_portfolio_asset_crosscheck(
                        private_account_state.get("performance_rows"),
                        portfolio_structure,
                    )
                    portfolio_watch_result = build_portfolio_watch_universe(
                        private_account_state.get("performance_rows"),
                        api_symbol_universe,
                        crosscheck_status=str(portfolio_quantity_crosscheck.get("status") or ""),
                    )
                    portfolio_watch_symbols = portfolio_watch_result.get("symbols", [])
                    portfolio_watch_status = str(portfolio_watch_result.get("status") or "UNKNOWN")
                    emit(
                        "PORTFOLIO_WATCH_UNIVERSE",
                        STATUS=portfolio_watch_status,
                        HOLDINGS=len(portfolio_watch_symbols),
                        IDENTITIES_EXACT="true" if portfolio_watch_status == "PORTFOLIO_WATCH_READY" else "false",
                        PRIVATE_VALUES_LOGGED="false",
                    )
                    emit(
                        "BROKER_PRIVATE_READONLY_PREFLIGHT",
                        MONEY_AVAILABLE=str(private_account_state.get("money_available")).lower(),
                        PERFORMANCE_AVAILABLE=str(private_account_state.get("performance_available")).lower(),
                        PERFORMANCE_ROWS=len(private_account_state.get("performance_rows") or []),
                        ASSET_FIELD_PRESENT=str(private_account_state.get("asset_field_present")).lower(),
                        OPEN_ORDER_LIST_AVAILABLE=str(private_account_state.get("orders_available")).lower(),
                        OPEN_ORDER_ROWS=len(private_account_state.get("orders") or []),
                        MONEY_FIELD_NAMES_JSON=json.dumps(
                            sorted(str(key) for key in (private_account_state.get("money") or {}).keys())[:40],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        PERFORMANCE_ROW_FIELD_NAMES_JSON=json.dumps(
                            sorted({
                                str(key)
                                for row in (private_account_state.get("performance_rows") or [])[:10]
                                if isinstance(row, dict)
                                for key in row.keys()
                            })[:60],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        ORDER_ROW_FIELD_NAMES_JSON=json.dumps(
                            sorted({
                                str(key)
                                for item in (private_account_state.get("orders") or [])[:10]
                                if isinstance(item, dict)
                                for key in (
                                    (item.get("order") if isinstance(item.get("order"), dict) else item).keys()
                                )
                            })[:60],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        PORTFOLIO_UI_AVAILABLE=str(portfolio_summary.get("available")).lower(),
                        PORTFOLIO_TABLES=portfolio_summary.get("table_count", 0),
                        PORTFOLIO_UI_ROWS=portfolio_summary.get("row_count", 0),
                        PORTFOLIO_HEADERS_JSON=json.dumps(
                            portfolio_summary.get("headers", []),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        PORTFOLIO_QUANTITY_CROSSCHECK_STATUS=portfolio_quantity_crosscheck.get("status", "UNKNOWN"),
                        PORTFOLIO_QUANTITY_MATCHED_ROWS=portfolio_quantity_crosscheck.get("matched_rows", 0),
                        PORTFOLIO_QUANTITY_MISMATCHED_ROWS=portfolio_quantity_crosscheck.get("mismatched_rows", 0),
                        PORTFOLIO_QUANTITY_CROSSCHECK_REASON=portfolio_quantity_crosscheck.get("reason", "none"),
                        SELLABLE_QUANTITY_VERIFIED="false",
                        PRIVATE_VALUES_LOGGED="false",
                    )

                emit("BROKER_SESSION_CONFIRMED", TEHRAN_TIME=now_tehran().isoformat(timespec="seconds"))
                next_poll = time.monotonic()
                while True:
                    local_now = now_tehran()
                    if not in_session_window(local_now):
                        break

                    # A lost or expired authenticated UI session stops monitoring;
                    # this version never repeatedly retries login.
                    try:
                        broker_host = (page.url.split("/", 3)[2] if "://" in page.url else "").lower()
                        if broker_host != "d.easytrader.ir":
                            emit("BROKER_SESSION_HOST_CHANGED", POLLS=polls)
                            return 4
                        if not page.locator(SUCCESS_SELECTOR).first.is_visible():
                            emit("BROKER_SESSION_LOST", POLLS=polls)
                            return 5
                        clock_text = page.locator(CLOCK_SELECTOR).first.inner_text(timeout=3_000).strip()
                        if not re.fullmatch(r"\d{1,2}:\d{2}:\d{2}", clock_text):
                            emit("BROKER_CLOCK_INVALID", POLLS=polls)
                            return 6
                        broker_hour, broker_minute, broker_second = (
                            int(part) for part in clock_text.split(":")
                        )
                        broker_seconds = broker_hour * 3600 + broker_minute * 60 + broker_second
                        local_clock = now_tehran()
                        local_seconds = (
                            local_clock.hour * 3600
                            + local_clock.minute * 60
                            + local_clock.second
                        )
                        clock_drift = abs(broker_seconds - local_seconds)
                        clock_drift = min(clock_drift, 86400 - clock_drift)
                        if clock_drift > 120:
                            emit("BROKER_CLOCK_DRIFT", POLLS=polls, DRIFT_SECONDS=clock_drift)
                            return 7
                    except Exception:
                        emit("BROKER_UI_UNAVAILABLE", POLLS=polls)
                        return 6

                    last_monitor_status = read_public_market_monitor_status()
                    # Market-wide flow pass every three minutes. The full fresh
                    # market-watch is first stratified by asset class and turnover;
                    # current-day ClientType is then fetched only for this sample.
                    # The bulk ClientTypeAll endpoint is deliberately not used for
                    # live decisions because it may represent the last trading day.
                    if polls % 3 == 0:
                        try:
                            smart_watch = fetch_market_watch(timeout=25, with_best_limits=True)
                            freshness = market_watch_freshness(
                                smart_watch.get("rows", []),
                                now=local_now,
                                max_age_seconds=240,
                            )
                            if freshness.get("status") != "FRESH":
                                smart_money_tracker = SmartMoneyTracker(
                                    history_size=3,
                                    min_confirmations=2,
                                )
                                capital_rotation_tracker.reset()
                                last_smart_money_status = "STALE_" + str(freshness.get("status"))
                                emit(
                                    "CAPITAL_FLOW_UNAVAILABLE",
                                    STATUS=last_smart_money_status,
                                    MARKET_ROWS=smart_watch.get("row_count", 0),
                                    LATEST_EVENT_TIME=freshness.get("latest_event_time"),
                                    EVENT_AGE_SECONDS=freshness.get("age_seconds"),
                                    LIVE_ORDERS_ENABLED="false",
                                )
                            else:
                                if api_symbol_universe:
                                    routed_universe = map_tsetmc_universe_to_broker(
                                        smart_watch.get("rows", []),
                                        api_symbol_universe,
                                        limit=300,
                                        now=local_now,
                                        max_age_seconds=240,
                                        rotation_slot=int(local_now.timestamp() // 180),
                                    )
                                    if len(routed_universe) >= 50:
                                        broker_quote_universe = routed_universe
                                        broker_quote_cursor = 0
                                        broker_quote_universe_updated_at = time.time()
                                        broker_quote_universe_source = "TSETMC_EXACT_CROSSWALK"
                                    emit(
                                        "BROKER_QUOTE_UNIVERSE",
                                        STATUS=(
                                            "READY_TSETMC_CROSSWALK"
                                            if broker_quote_universe_source == "TSETMC_EXACT_CROSSWALK"
                                            else "READY_NATIVE_FALLBACK"
                                            if len(broker_quote_universe) >= 50
                                            else "INSUFFICIENT_ACTIVE_SYMBOLS"
                                        ),
                                        MAPPED_SYMBOLS=len(routed_universe),
                                        QUOTE_UNIVERSE=len(broker_quote_universe),
                                        QUOTE_SOURCE=broker_quote_universe_source,
                                        MAX_AGE_SECONDS=600,
                                        MAPPING=(
                                            "UNIQUE_ACTIVE_EXACT_TICKER_AND_TSETMC_CODE"
                                            if broker_quote_universe_source == "TSETMC_EXACT_CROSSWALK"
                                            else "MOFID_ISIN_ONLY_NO_TSETMC_JOIN"
                                        ),
                                    )
                                flow_universe = select_flow_universe(
                                    smart_watch.get("rows", []),
                                    now=local_now,
                                    max_age_seconds=240,
                                )
                                selected_rows = flow_universe.get("rows", [])
                                selected_codes = [
                                    str(row.get("insCode") or row.get("ins_code") or "").strip()
                                    for row in selected_rows
                                    if str(row.get("insCode") or row.get("ins_code") or "").strip()
                                ]
                                if len(selected_codes) < 15:
                                    smart_money_tracker = SmartMoneyTracker(
                                        history_size=3,
                                        min_confirmations=2,
                                    )
                                    capital_rotation_tracker.reset()
                                    last_smart_money_status = "INSUFFICIENT_FRESH_FLOW_SAMPLE"
                                    emit(
                                        "CAPITAL_FLOW_UNAVAILABLE",
                                        STATUS=last_smart_money_status,
                                        MARKET_ROWS=smart_watch.get("row_count", 0),
                                        ELIGIBLE_FRESH_INSTRUMENTS=flow_universe.get("eligible_count", 0),
                                        SELECTED_FLOW_INSTRUMENTS=len(selected_codes),
                                        LIVE_ORDERS_ENABLED="false",
                                    )
                                else:
                                    client_types = fetch_client_type_snapshots(
                                        selected_codes,
                                        timeout=8,
                                        max_workers=8,
                                    )
                                    flow_success_pct = (
                                        client_types.get("row_count", 0) / len(selected_codes) * 100.0
                                    )
                                    if (
                                        client_types.get("row_count", 0) < 15
                                        or flow_success_pct < 60.0
                                    ):
                                        smart_money_tracker = SmartMoneyTracker(
                                            history_size=3,
                                            min_confirmations=2,
                                        )
                                        capital_rotation_tracker.reset()
                                        last_smart_money_status = "INSUFFICIENT_CURRENT_DAY_CLIENT_TYPE_COVERAGE"
                                        emit(
                                            "CAPITAL_FLOW_UNAVAILABLE",
                                            STATUS=last_smart_money_status,
                                            MARKET_ROWS=smart_watch.get("row_count", 0),
                                            SELECTED_FLOW_INSTRUMENTS=len(selected_codes),
                                            CURRENT_DAY_FLOW_ROWS=client_types.get("row_count", 0),
                                            CURRENT_DAY_FLOW_FAILURES=client_types.get("failed_count", 0),
                                            FLOW_REQUEST_SUCCESS_PCT=round(flow_success_pct, 1),
                                            LIVE_ORDERS_ENABLED="false",
                                        )
                                    else:
                                        flow_report = build_market_flow_report(
                                            selected_rows,
                                            client_types.get("rows", []),
                                            freshness=freshness,
                                            market_coverage=flow_universe.get("coverage", {}),
                                        )
                                        if (
                                            flow_report.get("eligible_instruments", 0) < 15
                                            or flow_report.get("flow_join_coverage_pct", 0) < 60.0
                                        ):
                                            smart_money_tracker = SmartMoneyTracker(
                                                history_size=3,
                                                min_confirmations=2,
                                            )
                                            capital_rotation_tracker.reset()
                                            last_smart_money_status = "INSUFFICIENT_JOINED_FLOW_COVERAGE"
                                            emit(
                                                "CAPITAL_FLOW_UNAVAILABLE",
                                                STATUS=last_smart_money_status,
                                                SELECTED_FLOW_INSTRUMENTS=len(selected_codes),
                                                MATCHED_ROWS=flow_report.get("matched_rows", 0),
                                                ELIGIBLE_INSTRUMENTS=flow_report.get("eligible_instruments", 0),
                                                FLOW_JOIN_COVERAGE_PCT=flow_report.get("flow_join_coverage_pct", 0),
                                                LIVE_ORDERS_ENABLED="false",
                                            )
                                        else:
                                            routed_observations = map_smart_money_observations(
                                                flow_report.get("observations", []),
                                                api_symbol_universe,
                                            )
                                            flow_report["observations"] = routed_observations
                                            sustained = smart_money_tracker.observe(
                                                routed_observations,
                                                complete_snapshot_codes=selected_codes,
                                            )
                                            rotation = capital_rotation_tracker.observe(flow_report)
                                            watchlist = build_sustained_flow_watchlist(
                                                sustained,
                                                rotation,
                                                limit_per_side=20,
                                            )
                                            asset_summary = {
                                                asset_class: {
                                                    "instruments": values.get("instruments", 0),
                                                    "eligible_instruments": values.get("eligible_instruments", 0),
                                                    "turnover_rial": values.get("turnover_rial", 0),
                                                    "market_turnover_coverage_pct": values.get("market_turnover_coverage_pct", 0),
                                                    "real_net_value_rial_estimate": values.get("real_net_value_rial_estimate", 0),
                                                    "legal_net_value_rial_estimate": values.get("legal_net_value_rial_estimate", 0),
                                                    "flow_balance_residual_rial_estimate": values.get("flow_balance_residual_rial_estimate", 0),
                                                    "institutional_net_flow_rial_estimate": values.get("legal_net_value_rial_estimate", 0),
                                                    "real_net_flow_turnover_pct": values.get("real_net_flow_turnover_pct", 0),
                                                    "legal_net_flow_turnover_pct": values.get("legal_net_flow_turnover_pct", 0),
                                                    "institutional_net_flow_turnover_pct": values.get("legal_net_flow_turnover_pct", 0),
                                                    "positive_legal_flow_share_pct": values.get("positive_legal_flow_share_pct", 0),
                                                    "flow_direction": values.get("flow_direction"),
                                                    "accumulation_watch": values.get("accumulation_watch", 0),
                                                    "distribution_warning": values.get("distribution_warning", 0),
                                                }
                                                for asset_class, values in flow_report.get("asset_flows", {}).items()
                                            }
                                            sample_summary = {
                                                "market_universe_rows": smart_watch.get("row_count", 0),
                                                "fresh_eligible_rows": flow_universe.get("eligible_count", 0),
                                                "selected_rows": len(selected_codes),
                                                "current_day_flow_rows": client_types.get("row_count", 0),
                                                "current_day_flow_failures": client_types.get("failed_count", 0),
                                                "flow_request_success_pct": round(flow_success_pct, 1),
                                                "class_coverage": flow_universe.get("coverage", {}),
                                            }
                                            last_smart_money_status = "OK"
                                            saved = save_capital_flow_snapshot(
                                                observed_at=local_now,
                                                freshness=freshness,
                                                flow_report=flow_report,
                                                rotation=rotation,
                                                sample=sample_summary,
                                                watchlist=watchlist,
                                            )
                                            emit(
                                                "MARKET_WIDE_CAPITAL_FLOW",
                                                STATUS="OK",
                                                MARKET_ROWS=smart_watch.get("row_count", 0),
                                                FRESH_ELIGIBLE_ROWS=flow_universe.get("eligible_count", 0),
                                                SELECTED_FLOW_ROWS=len(selected_codes),
                                                CURRENT_DAY_CLIENT_TYPE_ROWS=client_types.get("row_count", 0),
                                                FLOW_REQUEST_SUCCESS_PCT=round(flow_success_pct, 1),
                                                FLOW_JOIN_COVERAGE_PCT=flow_report.get("flow_join_coverage_pct", 0),
                                                ELIGIBLE_INSTRUMENTS=flow_report.get("eligible_instruments", 0),
                                                ACCUMULATION_WATCH=flow_report.get("accumulation_count", 0),
                                                DISTRIBUTION_WARNING=flow_report.get("distribution_count", 0),
                                                SUSTAINED_ACCUMULATIONS=sum(
                                                    1 for item in sustained
                                                    if item.get("sustained_state") == "SUSTAINED_ACCUMULATION"
                                                ),
                                                SUSTAINED_DISTRIBUTIONS=sum(
                                                    1 for item in sustained
                                                    if item.get("sustained_state") == "SUSTAINED_DISTRIBUTION"
                                                ),
                                                BROKER_EXACT_MAPPINGS=sum(
                                                    1 for item in routed_observations
                                                    if item.get("broker_mapping_status") == "EXACT_ACTIVE_MATCH"
                                                ),
                                                BROKER_UNMAPPED_OR_AMBIGUOUS=sum(
                                                    1 for item in routed_observations
                                                    if item.get("broker_mapping_status") != "EXACT_ACTIVE_MATCH"
                                                ),
                                                SUSTAINED_ROUTABLE_ACCUMULATIONS=sum(
                                                    1 for item in sustained
                                                    if item.get("sustained_state") == "SUSTAINED_ACCUMULATION"
                                                    and item.get("broker_mapping_status") == "EXACT_ACTIVE_MATCH"
                                                    and item.get("broker_isin")
                                                ),
                                                SUSTAINED_ROUTABLE_DISTRIBUTIONS=sum(
                                                    1 for item in sustained
                                                    if item.get("sustained_state") == "SUSTAINED_DISTRIBUTION"
                                                    and item.get("broker_mapping_status") == "EXACT_ACTIVE_MATCH"
                                                    and item.get("broker_isin")
                                                ),
                                                MARKET_FLOW_STATE=rotation.get("market_flow_state"),
                                                LEADING_SUSTAINED_INFLOW_CLASS=rotation.get("leading_sustained_inflow_class"),
                                                LEADING_SUSTAINED_OUTFLOW_CLASS=rotation.get("leading_sustained_outflow_class"),
                                                LEADING_CURRENT_INFLOW_CLASS=rotation.get("leading_current_inflow_class"),
                                                LEADING_CURRENT_OUTFLOW_CLASS=rotation.get("leading_current_outflow_class"),
                                                SUSTAINED_INFLOW_CLASSES=rotation.get("sustained_inflow_classes", 0),
                                                SUSTAINED_OUTFLOW_CLASSES=rotation.get("sustained_outflow_classes", 0),
                                                BUY_WATCH_CANDIDATES=len(watchlist.get("buy_watch", [])),
                                                DISTRIBUTION_WATCH_CANDIDATES=len(watchlist.get("distribution_watch", [])),
                                                BUY_WATCH_ITEMS_JSON=json.dumps(
                                                    watchlist.get("buy_watch", [])[:10],
                                                    ensure_ascii=False,
                                                    separators=(",", ":"),
                                                ),
                                                DISTRIBUTION_WATCH_ITEMS_JSON=json.dumps(
                                                    watchlist.get("distribution_watch", [])[:10],
                                                    ensure_ascii=False,
                                                    separators=(",", ":"),
                                                ),
                                                PAPER_WATCHLIST_STATUS=watchlist.get("status"),
                                                BROKER_ORDERS_SUBMITTED="false",
                                                ASSET_CLASS_FLOWS_JSON=json.dumps(
                                                    asset_summary,
                                                    ensure_ascii=False,
                                                    separators=(",", ":"),
                                                ),
                                                ASSET_ROTATION_JSON=json.dumps(
                                                    rotation.get("asset_rotation", []),
                                                    ensure_ascii=False,
                                                    separators=(",", ":"),
                                                ),
                                                SESSION_REPORT_SAVED=str(saved).lower(),
                                                FLOW_VALUE_METHOD=flow_report.get("flow_value_method", "UNKNOWN"),
                                                LIVE_ORDERS_ENABLED="false",
                                            )
                        except (MarketDataUnavailable, TimeoutError, OSError) as exc:
                            smart_money_tracker = SmartMoneyTracker(
                                history_size=3,
                                min_confirmations=2,
                            )
                            capital_rotation_tracker.reset()
                            last_smart_money_status = "SOURCE_ERROR_" + type(exc).__name__
                            emit(
                                "CAPITAL_FLOW_UNAVAILABLE",
                                STATUS=last_smart_money_status,
                                LIVE_ORDERS_ENABLED="false",
                            )
                        except Exception as exc:
                            smart_money_tracker = SmartMoneyTracker(
                                history_size=3,
                                min_confirmations=2,
                            )
                            capital_rotation_tracker.reset()
                            last_smart_money_status = "PROCESSING_ERROR_" + type(exc).__name__
                            emit(
                                "CAPITAL_FLOW_UNAVAILABLE",
                                STATUS=last_smart_money_status,
                                LIVE_ORDERS_ENABLED="false",
                            )
                    if not api_symbol_universe and market_auth_state.get("bearer_token"):
                        bearer_token = market_auth_state["bearer_token"]
                        api_symbol_universe, symbol_status = load_easytrader_symbol_universe(context, bearer_token)
                        emit(
                            "BROKER_READONLY_SYMBOL_CATALOGUE",
                            STATUS=symbol_status,
                            SYMBOLS=len(api_symbol_universe),
MARKET_CLASSES_JSON=json.dumps({
                                key: sum(1 for item in api_symbol_universe if item.get("market_class") == key)
                                for key in sorted({item.get("market_class", "instrument_specific") for item in api_symbol_universe})
                            }, ensure_ascii=False, separators=(",", ":")),

                            AUTH_TOKEN_PERSISTED="false",
                        )
                    if (
                        api_symbol_universe
                        and (
                            not broker_quote_universe
                            or time.time() - broker_quote_universe_updated_at > 600
                        )
                    ):
                        native_universe = select_broker_native_quote_universe(
                            api_symbol_universe,
                            limit=300,
                            rotation_slot=int(local_now.timestamp() // 600),
                        )
                        if len(native_universe) >= 50:
                            broker_quote_universe = native_universe
                            broker_quote_cursor = 0
                            broker_quote_universe_updated_at = time.time()
                            broker_quote_universe_source = "MOFID_NATIVE_CATALOGUE"
                            emit(
                                "BROKER_NATIVE_QUOTE_UNIVERSE",
                                STATUS="REFRESHED",
                                SYMBOLS=len(broker_quote_universe),
                                SOURCE="MOFID_CATALOGUE_NO_TSETMC_CROSSWALK",
                                LIVE_ORDERS_ENABLED="false",
                            )
                    if (
                        broker_quote_universe
                        and time.time() - broker_quote_universe_updated_at <= 600
                    ):
                        batch_size = 100
                        batch = broker_quote_universe[
                            broker_quote_cursor:broker_quote_cursor + batch_size
                        ]
                        if not batch:
                            broker_quote_cursor = 0
                            batch = broker_quote_universe[:batch_size]
                        quote_summary = fetch_easytrader_quote_batch(
                            context,
                            market_auth_state["bearer_token"],
                            batch,
                        )
                        sampled_at = time.time()
                        observations = quote_summary.get("observations", [])
                        fresh_observations = []
                        signal_observations = []
                        native_quote_count = 0
                        source_delay = max(0.0, sampled_at - broker_quote_universe_updated_at)
                        for observation in observations:
                            observation = dict(observation)
                            if observation.get("tsetmc_ins_code"):
                                raw_age = observation.get("market_watch_age_seconds")
                                try:
                                    effective_age = float(raw_age) + source_delay
                                except (TypeError, ValueError, OverflowError):
                                    continue
                                if not -60 <= effective_age <= 240:
                                    continue
                                observation["market_watch_age_seconds"] = round(effective_age)
                                signal_observations.append(observation)
                            else:
                                # Broker-sampled quotes are stored with capture time only.
                                # They are not promoted to TSETMC flow/strategy evidence.
                                observation["tsetmc_event_date"] = None
                                observation["tsetmc_event_time"] = None
                                observation["market_watch_age_seconds"] = None
                                native_quote_count += 1
                            fresh_observations.append(observation)
                        # Give every exact, cross-checked holding a dedicated quote
                        # each minute. Symbols already sampled in the rotating batch
                        # are skipped to avoid duplicate observations at one timestamp.
                        portfolio_isins = {str(item.get("isin") or "") for item in portfolio_watch_symbols}
                        sampled_isins = {str(item.get("isin") or "") for item in fresh_observations}
                        missing_portfolio_symbols = [
                            item for item in portfolio_watch_symbols
                            if str(item.get("isin") or "") not in sampled_isins
                        ]
                        portfolio_probe_status = "NOT_CONFIGURED"
                        if portfolio_watch_symbols:
                            portfolio_probe_status = "OK"
                            if missing_portfolio_symbols:
                                portfolio_quote_summary = fetch_easytrader_quote_batch(
                                    context,
                                    market_auth_state["bearer_token"],
                                    missing_portfolio_symbols,
                                    include_zero_turnover=True,
                                )
                                portfolio_probe_status = portfolio_quote_summary.get("status", "UNKNOWN")
                                for observation in portfolio_quote_summary.get("observations", []):
                                    observation = dict(observation)
                                    observation["tsetmc_ins_code"] = None
                                    observation["tsetmc_event_date"] = None
                                    observation["tsetmc_event_time"] = None
                                    observation["market_watch_age_seconds"] = None
                                    if observation.get("isin") not in sampled_isins:
                                        fresh_observations.append(observation)
                                        sampled_isins.add(observation.get("isin"))
                        if signal_observations:
                            opportunity_engine.observe(signal_observations, observed_at=sampled_at)
                        # Native Mofid quote history remains usable when TSETMC
                        # is unavailable. It is intentionally kept in a separate
                        # engine from TSETMC-crosswalk evidence.
                        if fresh_observations:
                            native_quote_engine.observe(fresh_observations, observed_at=sampled_at)
                        if fresh_observations:
                            try:
                                ingest_result = ingest_quote_batch(
                                    fresh_observations,
                                    captured_at_ms=int(sampled_at * 1000),
                                    trade_date=int(local_now.strftime("%Y%m%d")),
                                )
                                ingest_status = ingest_result.get("status", "UNKNOWN")
                                stored_quotes = ingest_result.get("stored_quotes", 0)
                            except (BrokerMarketFeedError, ValueError) as exc:
                                # Exception messages here are fixed machine codes only.
                                # Never log request bodies, tokens, cookies or quote values.
                                safe_code = re.sub(
                                    r"[^A-Z0-9_]+", "_", str(exc).upper()
                                ).strip("_")[:80]
                                ingest_status = "FAILED_" + (safe_code or type(exc).__name__.upper())
                                stored_quotes = 0
                                # On the first real 403, replay the same public quote
                                # identities/values with one deliberately invalid price.
                                # The Worker rejects this before its D1 write section.
                                if (
                                    not broker_feed_diagnostic_completed
                                    and "BROKER_FEED_HTTP_403" in str(exc)
                                    and fresh_observations
                                ):
                                    broker_feed_diagnostic_completed = True
                                    try:
                                        diagnostic = verify_quote_batch_without_write(
                                            fresh_observations,
                                            captured_at_ms=int(sampled_at * 1000),
                                            trade_date=int(local_now.strftime("%Y%m%d")),
                                        )
                                        emit(
                                            "BROKER_FEED_REAL_QUOTE_NO_WRITE_DIAGNOSTIC",
                                            STATUS=diagnostic.get("status", "UNKNOWN"),
                                            QUOTES=diagnostic.get("quote_rows", 0),
                                            SCHEMA_VALID_QUOTES=diagnostic.get("schema_valid_quotes", 0),
                                            DATABASE_WRITE="false",
                                        )
                                    except (BrokerMarketFeedError, ValueError) as diagnostic_exc:
                                        diagnostic_code = re.sub(
                                            r"[^A-Z0-9_]+", "_", str(diagnostic_exc).upper()
                                        ).strip("_")[:100]
                                        emit(
                                            "BROKER_FEED_REAL_QUOTE_NO_WRITE_DIAGNOSTIC",
                                            STATUS="FAILED",
                                            ERROR_CODE=diagnostic_code or type(diagnostic_exc).__name__.upper(),
                                            DATABASE_WRITE="false",
                                        )
                        else:
                            ingest_status = "NO_FRESH_QUOTES"
                            stored_quotes = 0
                        top_opportunities = opportunity_engine.rank(now=sampled_at, limit=10)
                        native_ranked = native_quote_engine.rank(now=sampled_at, limit=300)
                        portfolio_ranked = [
                            item for item in native_ranked
                            if str(item.get("isin") or "") in portfolio_isins
                        ]
                        portfolio_short_term_watch = sum(
                            1 for item in portfolio_ranked
                            if item.get("watch_state") == "SHORT_TERM_WATCH"
                        )
                        portfolio_declining_1h = sum(
                            1 for item in portfolio_ranked
                            if item.get("change_1h_pct") is not None
                            and float(item.get("change_1h_pct")) < 0
                        )
                        portfolio_native_evidence_count = len(portfolio_ranked)
                        portfolio_quote_rows = sum(
                            1 for item in fresh_observations
                            if str(item.get("isin") or "") in portfolio_isins
                        )
                        native_diagnostics = {}
                        native_candidates = []
                        for asset_class, policy in DEFAULT_NATIVE_POLICIES.items():
                            if market_state(asset_class, local_now) != "OPEN":
                                continue
                            diagnostic = qualify_native_quote_candidates(
                                native_ranked,
                                market_class=asset_class,
                                policy=policy,
                            )
                            native_diagnostics[asset_class] = {
                                "status": diagnostic["status"],
                                "universe_count": diagnostic["universe_count"],
                                "positive_breadth": diagnostic["positive_breadth"],
                                "candidate_count": len(diagnostic["candidates"]),
                            }
                            native_candidates.extend(diagnostic["candidates"])
                        native_candidates = sorted(
                            native_candidates,
                            key=lambda item: (-item["priority_score"], -item["change_1h_pct"]),
                        )[:5]
                        short_term_setups = sum(
                            1 for item in top_opportunities
                            if item.get("watch_state") == "SHORT_TERM_WATCH"
                        )
                        quote_field_names_json = "[]"
                        if not broker_quote_schema_logged and quote_summary.get("quote_field_names"):
                            quote_field_names_json = json.dumps(
                                quote_summary.get("quote_field_names", []),
                                ensure_ascii=False,
                                separators=(",", ":"),
                            )
                            broker_quote_schema_logged = True
                        emit(
                            "MOFID_READONLY_MARKET_SCAN",
                            POLL=polls + 1,
                            BATCH_START=broker_quote_cursor,
                            BATCH_SIZE=len(batch),
                            SYMBOL_UNIVERSE=len(broker_quote_universe),
                            FULL_BROKER_CATALOGUE=len(api_symbol_universe),
                            STATUS=quote_summary.get("status", "UNKNOWN"),
                            QUOTES=quote_summary.get("quote_rows", 0),
                            QUOTE_FIELD_NAMES_JSON=quote_field_names_json,
                            FRESH_QUOTES=len(fresh_observations),
                            TSETMC_SIGNAL_QUOTES=len(signal_observations),
                            MOFID_NATIVE_QUOTES=native_quote_count,
                            QUOTE_UNIVERSE_SOURCE=broker_quote_universe_source,
                            INGEST_STATUS=ingest_status,
                            INGESTED_QUOTES=stored_quotes,
                            TRADED_SYMBOLS=quote_summary.get("traded_rows", 0),
                            POSITIVE_MOVERS=quote_summary.get("positive_movers", 0),
                            MARKET_WINDOW=window_name,
                            MARKET_STATES_JSON=json.dumps({
                                key: market_state(key, local_now)
                                for key in ("equity", "fixed_income", "extended_fund", "gold_silver", "agriculture", "energy_instruments", "energy_physical")
                            }, ensure_ascii=False, separators=(",", ":")),
                            PORTFOLIO_WATCH_STATUS=portfolio_watch_status,
                            PORTFOLIO_QUOTE_STATUS=portfolio_probe_status,
                            PORTFOLIO_HOLDINGS= len(portfolio_watch_symbols),
                            PORTFOLIO_QUOTED=portfolio_quote_rows,
                            PORTFOLIO_TREND_EVIDENCE=portfolio_native_evidence_count,
                            PORTFOLIO_SHORT_TERM_WATCH=portfolio_short_term_watch,
                            PORTFOLIO_DECLINING_1H=portfolio_declining_1h,
                            PORTFOLIO_VALUES_LOGGED="false",
                            TOP_MOVERS_JSON=json.dumps(quote_summary.get("top_movers", []), ensure_ascii=False, separators=(",", ":")),
                            SHORT_TERM_WATCH_COUNT=short_term_setups,
                            TOP_OPPORTUNITIES_JSON=json.dumps(top_opportunities, ensure_ascii=False, separators=(",", ":")),
                            NATIVE_SIGNAL_DIAGNOSTICS_JSON=json.dumps(native_diagnostics, ensure_ascii=False, separators=(",", ":")),
                            NATIVE_CANDIDATE_COUNT=len(native_candidates),
                            NATIVE_CANDIDATES_JSON=json.dumps(native_candidates, ensure_ascii=False, separators=(",", ":")),
                            NATIVE_EXECUTION_GATE="SIGNAL_ONLY_ACCOUNT_AND_ORDER_GATES_NOT_RELEASED",
                            EVIDENCE="MOFID_NATIVE_QUOTES_NOT_BACKTEST_VALIDATED",
                        )
                        broker_quote_cursor = (
                            broker_quote_cursor + batch_size
                        ) % len(broker_quote_universe)
                    elif not api_token_warning_emitted:
                        reason = (
                            "NO_EXACT_TSETMC_CROSSWALK"
                            if api_symbol_universe else symbol_status
                        )
                        emit("MOFID_READONLY_MARKET_SCAN_UNAVAILABLE", STATUS=reason)
                        api_token_warning_emitted = True
                    new_surface = inspect_public_market_surface(page, public_market_paths)
                    if new_surface.get("public_market_network_paths"):
                        market_surface_paths = market_surface.get("public_market_network_paths", [])
                        if new_surface["public_market_network_paths"] != market_surface_paths:
                            market_surface["public_market_network_paths"] = new_surface["public_market_network_paths"]
                            emit(
                                "BROKER_MARKET_NETWORK_PATHS_UPDATED",
                                PATHS_JSON=json.dumps(market_surface["public_market_network_paths"], ensure_ascii=False),
                            )
                    polls += 1
                    # Inspect order-ticket metadata independently of Cloudflare health.
                    # Prefer an active Mofid-catalogue symbol; use the public monitor
                    # only as a fallback. The probe never clicks the final submit control.
                    if not order_form_probe_done:
                        order_form_probe_attempts += 1
                        symbol = get_catalogue_probe_symbol(
                            api_symbol_universe,
                            order_form_probe_attempts - 1,
                        )
                        symbol_source = "MOFID_ACTIVE_SYMBOL_CATALOGUE" if symbol else "PUBLIC_MARKET_MONITOR"
                        if not symbol:
                            symbol = get_top_market_symbol(order_form_probe_attempts - 1)
                        if symbol:
                            probe = probe_order_forms(page, symbol)
                            if probe.symbol_selected or order_form_probe_attempts >= 3:
                                order_form_probe_done = True
                                emit(
                                    "ORDER_FORM_PROBE",
                                    SYMBOL_SOURCE=symbol_source,
                                    BUY_FORM_READY=str(probe.buy_form_ready).lower(),
                                    SELL_FORM_READY=str(probe.sell_form_ready).lower(),
                                    OFFLINE_MODE_DETECTED=str(probe.offline_mode_detected).lower(),
                                    OFFLINE_RELATED_CONTROLS_JSON=json.dumps(
                                        list(probe.offline_related_controls)[:30],
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    )[:6000],
                                    VISIBLE_TICKET_CONTROLS_JSON=json.dumps(
                                        list(probe.visible_ticket_controls)[:50],
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    )[:10000],
                                    ATTEMPTS=order_form_probe_attempts,
                                    FINAL_SUBMIT_CLICKED="false",
                                    FIELD_VALUES_CAPTURED="false",
                                )
                        elif order_form_probe_attempts >= 3:
                            order_form_probe_done = True
                            emit(
                                "ORDER_FORM_PROBE_UNAVAILABLE",
                                STATUS="NO_ACTIVE_BROKER_SYMBOL_OR_PUBLIC_FALLBACK",
                                ATTEMPTS=order_form_probe_attempts,
                                FINAL_SUBMIT_CLICKED="false",
                            )
                    emit(
                        "SESSION_POLL",
                        POLL=polls,
                        TEHRAN_TIME=local_now.strftime("%H:%M:%S"),
                        MARKET_MONITOR_STATUS=last_monitor_status,
                        LIVE_ORDERS_ENABLED="false",
                    )
                    if max_polls and polls >= max_polls:
                        emit(
                            "SESSION_DIAGNOSTIC_POLL_LIMIT_REACHED",
                            POLL_LIMIT=max_polls,
                            LIVE_ORDERS_ENABLED="false",
                        )
                        break

                    # The Cloudflare Cron owns data collection; this Runner
                    # only checks session health and never duplicates snapshots.
                    time.sleep(POLL_SECONDS)

                emit(
                    "SESSION_FINISHED",
                    POLLS=polls,
                    LAST_MARKET_MONITOR=last_monitor_status,
                    LIVE_ORDERS_ENABLED="false",
                )
                return 0
            finally:
                try:
                    context.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        emit("SUPERVISOR_ERROR", ERROR_TYPE=type(exc).__name__)
        return 7


if __name__ == "__main__":
    sys.exit(main())
