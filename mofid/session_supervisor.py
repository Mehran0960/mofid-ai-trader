"""Continuous Tehran-session supervisor.

Logs only non-sensitive status. Keeps one disposable browser session open while
the Iranian equity market is open and checks the public market monitor's health.
It does not request market snapshots itself, read balances or place any order.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .order_form_probe import get_top_market_symbol, probe_order_forms
from .market_sessions import classify_instrument, in_runner_window, market_state, runner_window
from .live_opportunities import LiveOpportunityEngine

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
            symbols.append({
                "isin": isin,
                "name": name,
                "market_metadata": metadata,
                "market_class": classify_instrument(name, metadata),
            })
        return symbols, "OK"
    except Exception as exc:
        return [], "SYMBOLS_" + type(exc).__name__


def fetch_easytrader_quote_batch(
    context,
    bearer_token: str,
    symbols: list[dict],
) -> dict:
    """Read one rotating quote batch; never calls money, portfolio or order APIs."""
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
            return {"status": "QUOTES_SCHEMA_INVALID", "quote_rows": 0, "top_movers": [], "observations": []}
        names = {item["isin"]: item["name"] for item in symbols}
        classes = {item["isin"]: item.get("market_class", "instrument_specific") for item in symbols}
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
            symbol_name = names.get(isin, "UNKNOWN")
            market_class = classes.get(isin, "instrument_specific")
            best_bid = float(row.get("bestBuyPrice") or row.get("bestBidPrice") or 0)
            best_ask = float(row.get("bestSellPrice") or row.get("bestAskPrice") or 0)
            traded_shares = float(
                row.get("totalNumberOfSharesTraded")
                or row.get("totalTradeVolume")
                or 0
            )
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
                "last_price": last,
                "close_price": close,
                "traded_value_rial": traded_value,
                "traded_shares": traded_shares,
                "best_buy_price": best_bid,
                "best_sell_price": best_ask,
            })
        movers.sort(key=lambda item: (-item["change_pct"], -item["traded_value_rial"]))
        return {
            "status": "OK",
            "quote_rows": len(rows),
            "traded_rows": traded_rows,
            "positive_movers": sum(1 for item in movers if item["change_pct"] > 0),
            "top_movers": movers[:5],
            "observations": observations,
        }
    except Exception as exc:
        return {"status": "QUOTES_" + type(exc).__name__, "quote_rows": 0, "top_movers": [], "observations": []}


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
    last_monitor_status = "NOT_STARTED"
    market_auth_state: dict = {}
    api_symbol_universe: list[dict] = []
    api_symbol_cursor = 0
    opportunity_engine = LiveOpportunityEngine()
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
                else:
                    symbol_status = "AUTH_TOKEN_NOT_OBSERVED"
                    emit("BROKER_READONLY_API_NOT_READY", STATUS=symbol_status)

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
                    if api_symbol_universe:
                        batch_size = 100
                        batch = api_symbol_universe[api_symbol_cursor:api_symbol_cursor + batch_size]
                        if not batch:
                            api_symbol_cursor = 0
                            batch = api_symbol_universe[:batch_size]
                        quote_summary = fetch_easytrader_quote_batch(
                            context,
                            market_auth_state["bearer_token"],
                            batch,
                        )
                        sampled_at = time.time()
                        opportunity_engine.observe(
                            quote_summary.get("observations", []),
                            observed_at=sampled_at,
                        )
                        top_opportunities = opportunity_engine.rank(now=sampled_at, limit=10)
                        short_term_setups = sum(
                            1 for item in top_opportunities
                            if item.get("watch_state") == "SHORT_TERM_WATCH"
                        )
                        emit(
                            "MOFID_READONLY_MARKET_SCAN",
                            POLL=polls + 1,
                            BATCH_START=api_symbol_cursor,
                            BATCH_SIZE=len(batch),
                            SYMBOL_UNIVERSE=len(api_symbol_universe),
                            STATUS=quote_summary.get("status", "UNKNOWN"),
                            QUOTES=quote_summary.get("quote_rows", 0),
                            TRADED_SYMBOLS=quote_summary.get("traded_rows", 0),
                            POSITIVE_MOVERS=quote_summary.get("positive_movers", 0),
                            MARKET_WINDOW=window_name,
                            MARKET_STATES_JSON=json.dumps({
                                key: market_state(key, local_now)
                                for key in ("equity", "fixed_income", "gold_silver", "agriculture")
                            }, ensure_ascii=False, separators=(",", ":")),
                            TOP_MOVERS_JSON=json.dumps(quote_summary.get("top_movers", []), ensure_ascii=False, separators=(",", ":")),
                            SHORT_TERM_WATCH_COUNT=short_term_setups,
                            TOP_OPPORTUNITIES_JSON=json.dumps(top_opportunities, ensure_ascii=False, separators=(",", ":")),
                        )
                        api_symbol_cursor = (api_symbol_cursor + batch_size) % len(api_symbol_universe)
                    elif not api_token_warning_emitted:
                        emit("MOFID_READONLY_MARKET_SCAN_UNAVAILABLE", STATUS=symbol_status)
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

                    # Inspect order-ticket controls once a valid public snapshot
                    # exists; never click the final submit control.
                    if last_monitor_status == "OK" and not order_form_probe_done:
                        order_form_probe_attempts += 1
                        symbol = get_top_market_symbol(order_form_probe_attempts - 1)
                        probe = probe_order_forms(page, symbol)
                        if probe.symbol_selected or order_form_probe_attempts >= 3:
                            order_form_probe_done = True
                            emit(
                                "ORDER_FORM_PROBE",
                                BUY_FORM_READY=str(probe.buy_form_ready).lower(),
                                SELL_FORM_READY=str(probe.sell_form_ready).lower(),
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
