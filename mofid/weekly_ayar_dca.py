"""Fresh, read-only broker UI probe for the weekly AYAR DCA project.

This first stage discovers the live EasyTrader buy-ticket modes and their
visible controls. It never submits, edits, or cancels an order and never logs
credentials, bearer tokens, field values, balances, or private order data.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping
from urllib.parse import urlparse, urlsplit
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .market_sessions import classify_instrument
from .weekly_ayar_dca_policy import DcaPolicyError, calculate_weekly_order

APP_URL = "https://d.easytrader.ir/"
LOGIN_URL = "https://login.emofid.com/Login"
API_BASE = "https://api-mts.orbis.easytrader.ir"
USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
LOGIN_SUBMIT_SELECTOR = "#primary_form button"
LOGIN_SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'

SEARCH_MENU = 'li[data-cy="search-menu-icon"]'
SEARCH_INPUT = 'input[data-cy="layout-search-input"]'
SEARCH_ITEMS = '[data-cy^="search-item-name-"]'
BUY_PANEL = '[data-cy="order-buy-btn"]'
SELL_PANEL = '[data-cy="order-sell-btn"]'
FORM_SYMBOL = '[data-cy="order-form-header-symbol-name"]'
MODE_TABS = "button.order-form-buy-tab.tab-button"
PRICE_INPUT = 'input[data-cy="order-form-input-price"]'
QUANTITY_INPUT = 'input[data-cy="order-form-input-quantity"]'
BUY_SUBMIT = '[data-cy="oms-order-form-submit-button-buy"]'

EXPECTED_SYMBOL = "عیار"
KNOWN_MODES = ("عادی", "هوشمند", "آفلاین")
TEHRAN = ZoneInfo("Asia/Tehran")
PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _safe_text(value: object, max_len: int = 100) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:max_len]


def _normalise(value: object) -> str:
    text = _safe_text(value, 200).replace("ي", "ی").replace("ك", "ک")
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff\s]+", "", text)


ALLOWED_EASYTRADER_HOSTS = frozenset({"d.easytrader.ir", "easytrader.ir"})


def _is_authenticated_shell(page) -> bool:
    """Confirm HTTPS EasyTrader origin with no remaining password form."""
    try:
        try:
            if page.locator(LOGIN_SUCCESS_SELECTOR).first.is_visible():
                return True
        except Exception:
            pass
        password_count = page.locator('input[type="password"]').count()
        parsed = urlsplit(page.url)
        return (
            parsed.scheme == "https"
            and parsed.hostname in ALLOWED_EASYTRADER_HOSTS
            and password_count == 0
        )
    except Exception:
        return False


def _auth_diagnostic(page) -> dict[str, Any]:
    """Return only non-sensitive authentication-state metadata."""
    try:
        parsed = urlsplit(page.url)
        return {
            "host": parsed.hostname or "",
            "scheme": parsed.scheme,
            "password_field_count": page.locator('input[type="password"]').count(),
            "username_field_count": page.locator(USER_SELECTOR).count(),
            "login_button_count": page.locator(LOGIN_SUBMIT_SELECTOR).count(),
            "success_marker_visible": page.locator(LOGIN_SUCCESS_SELECTOR).count() == 1
                and page.locator(LOGIN_SUCCESS_SELECTOR).first.is_visible(),
            "otp_field_count": page.locator(
                'input[autocomplete="one-time-code"], input[name*="otp" i], input[name*="code" i]'
            ).count(),
            "alert_element_count": page.locator('[role="alert"], .alert, .error-message').count(),
        }
    except Exception:
        return {"diagnostic": "unavailable"}


def _wait_for_authenticated_shell(page, timeout_ms: int) -> bool:
    deadline = time.monotonic() + max(0, timeout_ms) / 1000
    while True:
        if _is_authenticated_shell(page):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        page.wait_for_timeout(min(250, max(1, int(remaining * 1000))))


def _capture_login(page, username: str, password: str) -> str:
    token_holder: dict[str, str] = {}

    def on_request(request) -> None:
        try:
            if "api-mts.orbis.easytrader.ir" not in request.url:
                return
            value = request.headers.get("authorization", "")
            if value.startswith("Bearer ") and len(value) > 500:
                token_holder["token"] = value[7:]
        except Exception:
            return

    page.on("request", on_request)
    # Commit is sufficient here: waiting for every app resource can time out
    # before the login form becomes usable on a slow broker edge.
    try:
        page.goto(APP_URL, wait_until="commit", timeout=35_000)
    except PlaywrightTimeoutError:
        # Some broker edges fail to commit the app-root redirect. Fall back only
        # to Mofid's official unified-login origin; do not bypass any challenge.
        try:
            page.locator(USER_SELECTOR).wait_for(state="visible", timeout=5_000)
        except PlaywrightTimeoutError:
            try:
                page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=25_000)
            except PlaywrightTimeoutError:
                try:
                    page.locator(USER_SELECTOR).wait_for(state="visible", timeout=8_000)
                except PlaywrightTimeoutError:
                    raise RuntimeError("LOGIN_PAGE_NAVIGATION_NOT_READY") from None
    try:
        page.locator(USER_SELECTOR).wait_for(state="visible", timeout=20_000)
        page.locator(PASSWORD_SELECTOR).wait_for(state="visible", timeout=5_000)
    except PlaywrightTimeoutError:
        print("AUTH_DIAGNOSTIC_JSON=" + json.dumps(_auth_diagnostic(page), sort_keys=True))
        raise RuntimeError("KNOWN_LOGIN_FORM_NOT_FOUND") from None

    page.locator(USER_SELECTOR).fill(username)
    page.locator(PASSWORD_SELECTOR).fill(password)
    page.locator(LOGIN_SUBMIT_SELECTOR).first.click()
    if not _wait_for_authenticated_shell(page, 30_000):
        print("AUTH_DIAGNOSTIC_JSON=" + json.dumps(_auth_diagnostic(page), sort_keys=True))
        raise RuntimeError("LOGIN_NOT_CONFIRMED_OR_SECOND_FACTOR_REQUIRED")

    # Reload the authenticated app root so normal broker API calls expose the
    # bearer to this in-memory listener. Do not wait for all remote resources.
    try:
        page.goto(APP_URL, wait_until="commit", timeout=30_000)
    except PlaywrightTimeoutError:
        if not _is_authenticated_shell(page):
            raise RuntimeError("AUTHENTICATED_RELOAD_NAVIGATION_NOT_READY") from None
    if not _wait_for_authenticated_shell(page, 20_000):
        raise RuntimeError("AUTHENTICATED_SESSION_NOT_CONFIRMED_AFTER_RELOAD")
    deadline = time.monotonic() + 15
    while "token" not in token_holder and time.monotonic() < deadline:
        page.wait_for_timeout(250)
    page.remove_listener("request", on_request)
    if "token" not in token_holder:
        raise RuntimeError("BROKER_AUTH_TOKEN_NOT_OBSERVED")
    if (urlparse(page.url).hostname or "").lower() != "d.easytrader.ir":
        raise RuntimeError("UNEXPECTED_AUTHENTICATED_HOST")
    return token_holder.pop("token")


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "Accept-Language": "fa",
        "Origin": "https://d.easytrader.ir",
        "Referer": APP_URL,
    }


# A single bounded retry is allowed for 403 on this read-only broker catalogue/
# quote API because the same authenticated session has previously returned
# transient edge denials. Persistent 403 remains a hard stop; no mutation API
# is called by this module.
RETRYABLE_HTTP_STATUSES = frozenset({403, 408, 425, 429, 500, 502, 503, 504})


def _request_with_retries(
    context,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    data: str | None = None,
    attempts: int = 3,
    timeout_ms: int = 30_000,
):
    """Retry transient broker API timeouts without exposing response contents."""
    if method not in {"get", "post"} or attempts < 1:
        raise RuntimeError("BROKER_API_RETRY_CONFIGURATION_INVALID")
    request_method = getattr(context.request, method)
    for attempt in range(attempts):
        try:
            kwargs = {"headers": headers, "timeout": timeout_ms}
            if data is not None:
                kwargs["data"] = data
            response = request_method(url, **kwargs)
        except Exception as exc:
            message = str(exc).upper()
            retryable = (
                isinstance(exc, PlaywrightTimeoutError)
                or "ETIMEDOUT" in message
                or "TIMED OUT" in message
                or "TIMEOUT" in message
            )
            if retryable and attempt + 1 < attempts:
                time.sleep(0.75 * (attempt + 1))
                continue
            if retryable:
                raise RuntimeError("BROKER_API_REQUEST_TIMEOUT") from None
            raise RuntimeError(
                "BROKER_API_REQUEST_FAILED_" + type(exc).__name__.upper()
            ) from None

        status = int(response.status)
        retry_limit = min(attempts, 2) if status == 403 else attempts
        if status in RETRYABLE_HTTP_STATUSES and attempt + 1 < retry_limit:
            time.sleep(0.75 * (attempt + 1))
            continue
        if status != 200:
            raise RuntimeError("BROKER_API_HTTP_" + str(status))
        return response

    raise RuntimeError("BROKER_API_RETRIES_EXHAUSTED")


def _resolve_ayar(context, token: str) -> tuple[str, str]:
    response = _request_with_retries(
        context,
        "post",
        API_BASE + "/symbols/api/symbols/all",
        data=json.dumps({"hash": "null"}),
        headers={**_headers(token), "Content-Type": "application/json"},
    )
    try:
        payload = response.json()
    except Exception:
        raise RuntimeError("BROKER_SYMBOL_CATALOGUE_JSON_INVALID") from None
    rows = payload.get("symbols") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        raise RuntimeError("BROKER_SYMBOL_CATALOGUE_SCHEMA_INVALID")
    matches_by_isin: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, Mapping) or row.get("isActive") is not True:
            continue
        name = _safe_text(row.get("symbolName"), 80)
        isin = _safe_text(row.get("symbolIsin"), 40).upper()
        if _normalise(name) != _normalise(EXPECTED_SYMBOL):
            continue
        if not re.fullmatch(r"IR[A-Z0-9]{10}", isin):
            continue
        metadata = " ".join(
            _safe_text(row.get(key), 100)
            for key in (
                "symbolTitle", "marketName", "marketType", "boardName",
                "symbolType", "instrumentType", "groupName", "category",
                "industryName",
            )
        )
        if classify_instrument(name, metadata) != "gold_silver":
            continue
        # The catalogue may repeat a single instrument in multiple sections.
        matches_by_isin.setdefault(isin, name)

    if len(matches_by_isin) != 1:
        raise RuntimeError(
            "AYAR_EXACT_ACTIVE_GOLD_FUND_MATCH_COUNT_" + str(len(matches_by_isin))
        )
    isin, name = next(iter(matches_by_isin.items()))
    return name, isin


def _integer_field(source: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        raw = source.get(key)
        if raw is None or isinstance(raw, bool):
            continue
        text = str(raw).strip().translate(PERSIAN_DIGITS).translate(ARABIC_DIGITS)
        text = text.replace(",", "").replace("٬", "").replace(" ", "")
        try:
            number = float(text)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number >= 0 and number.is_integer():
            return int(number)
    return None


def _response_age_seconds(response, now: datetime) -> float | None:
    """Age of the HTTP quote response, never the age of the last trade."""
    try:
        date_value = response.header_value("date")
    except Exception:
        headers = getattr(response, "headers", {})
        if callable(headers):
            try:
                headers = headers()
            except Exception:
                headers = {}
        date_value = headers.get("date") if isinstance(headers, Mapping) else None

    if not isinstance(date_value, str) or not date_value.strip():
        return None
    try:
        response_time = parsedate_to_datetime(date_value)
    except (TypeError, ValueError, OverflowError):
        return None
    if response_time.tzinfo is None or response_time.utcoffset() is None:
        response_time = response_time.replace(tzinfo=timezone.utc)

    age_header = None
    try:
        age_value = response.header_value("age")
        if age_value is not None:
            age_header = float(age_value)
    except Exception:
        pass
    if age_header is not None and (
        not math.isfinite(age_header) or age_header < 0
    ):
        return None

    age = (now.astimezone(timezone.utc) - response_time.astimezone(timezone.utc)).total_seconds()
    if not math.isfinite(age) or age < -5:
        return None
    # HTTP Age accounts for any cache residence not reflected in Date.
    return max(0.0, age, age_header or 0.0)


def _evaluate_dca_policy(
    quote: Mapping[str, Any] | None,
    money: Mapping[str, Any] | None,
    *,
    quote_response_age_seconds: float | None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Evaluate DCA guards using fresh HTTP response time, not last trade time."""
    current = now or datetime.now(TEHRAN)
    from .weekly_ayar_dca_policy import is_dca_evaluation_window
    if not is_dca_evaluation_window(current):
        return {"status": "BLOCKED", "reason": "OUTSIDE_REGULAR_TEHRAN_MARKET_WINDOW"}

    if not isinstance(quote, Mapping) or not isinstance(money, Mapping):
        return {"status": "BLOCKED", "reason": "BROKER_QUOTE_OR_MONEY_UNAVAILABLE"}

    state_values = [
        _safe_text(quote.get(key), 12).upper()
        for key in ("stateCode", "symbolState")
        if quote.get(key) is not None
    ]
    if len(state_values) < 2:
        return {"status": "BLOCKED", "reason": "BROKER_SYMBOL_STATE_UNKNOWN"}
    if any(value != "A" for value in state_values):
        return {"status": "BLOCKED", "reason": "BROKER_SYMBOL_NOT_ACTIVE"}

    if quote_response_age_seconds is None:
        return {"status": "BLOCKED", "reason": "BROKER_QUOTE_RESPONSE_TIMESTAMP_UNKNOWN"}

    available_cash = _integer_field(money, "buyPowerT0")
    if available_cash is None:
        available_cash = _integer_field(money, "t0")
    if available_cash is None:
        return {"status": "BLOCKED", "reason": "AVAILABLE_BUYING_POWER_UNKNOWN"}

    fields = {
        "best_ask_rial": _integer_field(quote, "bestSellPrice", "askPrice"),
        "best_bid_rial": _integer_field(quote, "bestBuyPrice", "bidPrice"),
        "low_allowed_price_rial": _integer_field(quote, "lowAllowedPrice"),
        "high_allowed_price_rial": _integer_field(quote, "highAllowedPrice"),
        "price_tick_size_rial": _integer_field(quote, "priceTickSize"),
        "min_quantity": _integer_field(quote, "minValidBuyVolume"),
        "max_quantity": _integer_field(quote, "maxValidBuyVolume"),
    }
    if any(value is None for value in fields.values()):
        return {"status": "BLOCKED", "reason": "BROKER_QUOTE_FIELDS_INCOMPLETE"}

    buy_depth = _integer_field(quote, "bestBuyQuantity", "topBuyVolume")
    sell_depth = _integer_field(quote, "bestSellQuantity", "topSellVolume")
    if buy_depth is None or sell_depth is None or buy_depth <= 0 or sell_depth <= 0:
        return {"status": "BLOCKED", "reason": "LIVE_ORDERBOOK_DEPTH_UNAVAILABLE"}

    try:
        calculate_weekly_order(
            now=current,
            symbol=EXPECTED_SYMBOL,
            quote_response_age_seconds=quote_response_age_seconds,
            available_cash_rial=available_cash,
            **fields,
        )
    except DcaPolicyError as exc:
        return {"status": "BLOCKED", "reason": str(exc)}
    except Exception:
        return {"status": "BLOCKED", "reason": "DCA_POLICY_EVALUATION_ERROR"}

    # Deliberately discard the computed price, quantity and balances.
    return {"status": "PASS_DRY_RUN", "reason": "POLICY_CHECKS_PASSED_NOT_SUBMITTED"}


def _probe_broker_schema(context, token: str, isin: str) -> dict[str, Any]:
    """Report only field names for the AYAR quote and account-money responses."""
    result: dict[str, Any] = {}
    headers = _headers(token)
    quote_row: Mapping[str, Any] | None = None
    quote_response_age: float | None = None
    money_payload: Mapping[str, Any] | None = None
    try:
        quote_response = _request_with_retries(
            context,
            "post",
            API_BASE + "/symbols/api/marketdata/v2",
            data=json.dumps([isin]),
            headers={
                **headers,
                "Content-Type": "application/json",
                "Cache-Control": "no-cache, no-store",
                "Pragma": "no-cache",
            },
        )
        quote_response_age = _response_age_seconds(
            quote_response, datetime.now(TEHRAN)
        )
        payload = quote_response.json()
    except RuntimeError as exc:
        result["quote_error"] = str(exc)
        payload = None
    except Exception:
        result["quote_error"] = "BROKER_QUOTE_JSON_INVALID"
        payload = None
    if payload is not None:
        rows = payload if isinstance(payload, list) else (
            payload.get("marketData") if isinstance(payload, Mapping) else None
        )
        result["quote_payload_type"] = type(payload).__name__
        result["quote_container_keys"] = sorted(
            str(k)[:80] for k in payload.keys()
        ) if isinstance(payload, Mapping) else []
        if isinstance(rows, list):
            matches = [
                row for row in rows
                if isinstance(row, Mapping)
                and str(row.get("symbolIsin") or "").strip().upper() == isin
            ]
            result["quote_match_count"] = len(matches)
            quote_row = matches[0] if len(matches) == 1 else None
            result["quote_field_names"] = sorted(
                str(k)[:80] for k in matches[0].keys()
            ) if len(matches) == 1 else []
            if len(matches) == 1:
                selected_fields = (
                    "askPrice", "bestBuyPrice", "bestBuyQuantity",
                    "bestSellPrice", "bestSellQuantity", "bidPrice",
                    "highAllowedPrice", "lowAllowedPrice", "maxValidBuyVolume",
                    "maxValidSellVolume", "minValidBuyVolume", "minValidSellVolume",
                    "priceTickSize", "stateCode", "symbolState",
                    "lastTradedDateTime", "symbolIsin",
                )
                result["quote_field_types"] = {
                    key: type(matches[0][key]).__name__
                    for key in selected_fields if key in matches[0]
                }
                # Last traded time is historical context, not a quote-freshness clock.
                result["quote_state_metadata"] = {
                    key: _safe_text(matches[0].get(key), 40)
                    for key in ("stateCode", "symbolState")
                    if matches[0].get(key) is not None
                }
        result["quote_response_freshness"] = (
            "TIME_UNKNOWN" if quote_response_age is None
            else "FRESH" if quote_response_age <= 10
            else "STALE"
        )
        else:
            result["quote_match_count"] = 0
            result["quote_field_names"] = []

    try:
        money_response = _request_with_retries(
            context, "get", API_BASE + "/easy/api/money", headers=headers
        )
        raw_money_payload = money_response.json()
        result["money_payload_type"] = type(raw_money_payload).__name__
        money_payload = (
            raw_money_payload if isinstance(raw_money_payload, Mapping) else None
        )
        result["money_field_names"] = sorted(
            str(k)[:80] for k in money_payload.keys()
        ) if isinstance(money_payload, Mapping) else []
        if isinstance(money_payload, Mapping):
            result["money_field_types"] = {
                key: type(money_payload[key]).__name__
                for key in ("buyPowerT0", "t0", "buyPowerT1", "t1")
                if key in money_payload
            }
    except RuntimeError as exc:
        result["money_error"] = str(exc)
    except Exception:
        result["money_error"] = "BROKER_MONEY_JSON_INVALID"

    policy = _evaluate_dca_policy(
        quote_row,
        money_payload,
        quote_response_age_seconds=quote_response_age,
    )
    result["dca_policy_status"] = policy["status"]
    result["dca_policy_reason"] = policy["reason"]
    return result


def _single_visible_locator(page, selector: str, error_code: str):
    """Return one visible match, ignoring hidden responsive duplicates."""
    locator = page.locator(selector)
    visible = []
    for index in range(locator.count()):
        candidate = locator.nth(index)
        try:
            if candidate.is_visible():
                visible.append(candidate)
        except Exception:
            continue
    if len(visible) != 1:
        raise RuntimeError(error_code + "_VISIBLE_COUNT_" + str(len(visible)))
    return visible[0]


def _navigation_diagnostics(page) -> dict[str, Any]:
    """Collect safe readiness metadata for the broker navigation shell."""
    try:
        return page.evaluate(
            """() => {
              const wanted = [
                'li[data-cy="search-menu-icon"]',
                'li[data-cy="portfolio-menu-icon"]'
              ];
              const rows = wanted.flatMap(selector =>
                [...document.querySelectorAll(selector)].slice(0,4).map(element => {
                  const rect = element.getBoundingClientRect();
                  const style = getComputedStyle(element);
                  return {
                    data_cy: String(element.getAttribute("data-cy") || ""),
                    class_name: String(typeof element.className === "string" ? element.className : ""),
                    role: String(element.getAttribute("role") || ""),
                    aria_expanded: String(element.getAttribute("aria-expanded") || ""),
                    visible: String(rect.width > 0 && rect.height > 0 &&
                      style.display !== "none" && style.visibility !== "hidden"),
                    child_tags: [...element.children].slice(0,8).map(child =>
                      String(child.tagName || "").toLowerCase()
                    )
                  };
                })
              );
              const active = document.activeElement;
              return {
                navigation: rows,
                active_element: active ? {
                  tag: String(active.tagName || "").toLowerCase(),
                  data_cy: String(active.getAttribute("data-cy") || ""),
                  role: String(active.getAttribute("role") || "")
                } : null,
                document_ready_state: String(document.readyState || "")
              };
            }"""
        )
    except Exception:
        return {"diagnostic": "unavailable"}


def _search_control_diagnostics(page) -> list[dict[str, str]]:
    """Collect selector metadata only; never inspect input values or text content."""
    try:
        rows = page.locator("input, textarea, [role='combobox']").evaluate_all(
            """elements => elements.slice(0,40).map(element => {
              const rect = element.getBoundingClientRect();
              const style = getComputedStyle(element);
              const visible = rect.width > 0 && rect.height > 0 &&
                style.display !== "none" && style.visibility !== "hidden";
              return {
                tag: String(element.tagName || "").toLowerCase(),
                type: String(element.getAttribute("type") || ""),
                data_cy: String(element.getAttribute("data-cy") || ""),
                name: String(element.getAttribute("name") || ""),
                placeholder: String(element.getAttribute("placeholder") || ""),
                aria_label: String(element.getAttribute("aria-label") || ""),
                role: String(element.getAttribute("role") || ""),
                class_name: String(typeof element.className === "string" ? element.className : ""),
                visible: String(visible),
                disabled: String(Boolean(element.disabled))
              };
            })"""
        )
    except Exception:
        return []
    keys = {
        "tag", "type", "data_cy", "name", "placeholder",
        "aria_label", "role", "class_name", "visible", "disabled",
    }
    return [
        {key: _safe_text(row.get(key), 100) for key in keys if key in row}
        for row in rows if isinstance(row, dict)
    ][:40]


def _open_buy_ticket(page, symbol_name: str) -> None:
    # Mirror the already-proven read-only account flow: open the portfolio tab
    # once so the Angular shell, search route and lazy-loaded controls hydrate.
    portfolio = _single_visible_locator(
        page, 'li[data-cy="portfolio-menu-icon"]', "PORTFOLIO_MENU"
    )
    portfolio.click(timeout=8_000)
    page.wait_for_timeout(2_500)
    try:
        page.wait_for_function(
            """() => [...document.querySelectorAll('table, [role="grid"], .ag-root')]
              .some(root => {
                const rect = root.getBoundingClientRect();
                const style = getComputedStyle(root);
                return rect.width > 0 && rect.height > 0 &&
                  style.display !== "none" && style.visibility !== "hidden";
              })""",
            timeout=8_000,
        )
    except PlaywrightTimeoutError:
        # Some accounts render an alternate portfolio grid; the known menu
        # and active page are sufficient to continue to the symbol search.
        pass

    _single_visible_locator(page, SEARCH_MENU, "SYMBOL_SEARCH_MENU").click(timeout=8_000)
    try:
        page.wait_for_function(
            """() => [...document.querySelectorAll('input[data-cy="layout-search-input"]')]
              .some(element => {
                const rect = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                  style.display !== "none" && style.visibility !== "hidden";
              })""",
            timeout=10_000,
        )
        search = _single_visible_locator(page, SEARCH_INPUT, "SYMBOL_SEARCH_INPUT")
    except Exception:
        print("SEARCH_CONTROLS_SAFE_JSON=" + json.dumps(
            {
                "inputs": _search_control_diagnostics(page),
                "navigation": _navigation_diagnostics(page),
            },
            ensure_ascii=False, sort_keys=True
        ))
        raise RuntimeError("SEARCH_INPUT_NOT_RENDERED_AFTER_MENU_OPEN") from None
    search.fill(symbol_name)

    items = page.locator(SEARCH_ITEMS)
    expected_data_cy = "search-item-name-" + symbol_name
    exact = []
    # Mirror the prior proven order-form probe: async search suggestions can
    # appear after the search input accepts text, so poll briefly for the exact
    # data-cy identity rather than relying on rendered label formatting.
    for _ in range(20):
        exact = []
        for index in range(items.count()):
            item = items.nth(index)
            try:
                if not item.is_visible():
                    continue
                if (item.get_attribute("data-cy") or "") == expected_data_cy:
                    exact.append(item)
            except Exception:
                continue
        if exact:
            break
        page.wait_for_timeout(250)
    if len(exact) != 1:
        candidates = []
        for index in range(min(items.count(), 12)):
            item = items.nth(index)
            try:
                if item.is_visible():
                    candidates.append({
                        "data_cy": _safe_text(item.get_attribute("data-cy"), 120),
                        "label": _safe_text(item.inner_text(timeout=1_000), 100),
                    })
            except Exception:
                continue
        print("AYAR_SEARCH_CANDIDATES_SAFE_JSON=" + json.dumps(
            candidates, ensure_ascii=False, sort_keys=True
        ))
        raise RuntimeError("EXACT_AYAR_SEARCH_DATA_CY_MATCH_COUNT_" + str(len(exact)))
    exact[0].click(timeout=8_000)

    # Match the established account snapshot flow: allow both side panels and
    # then the selected ticket header to render before reading the UI.
    try:
        page.locator(BUY_PANEL).first.wait_for(state="visible", timeout=10_000)
        page.locator(SELL_PANEL).first.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError:
        print("ORDER_PANELS_SAFE_JSON=" + json.dumps(
            {
                "buy_panel_count": page.locator(BUY_PANEL).count(),
                "buy_panel_visible": _navigation_diagnostics(page),
                "sell_panel_count": page.locator(SELL_PANEL).count(),
                "search_controls": _search_control_diagnostics(page),
            },
            ensure_ascii=False, sort_keys=True
        ))
        raise RuntimeError("ORDER_SIDE_PANELS_NOT_RENDERED") from None

    _single_visible_locator(page, BUY_PANEL, "BUY_PANEL").click(timeout=8_000)
    try:
        page.locator(FORM_SYMBOL).first.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError:
        print("ORDER_TICKET_SAFE_JSON=" + json.dumps(
            {
                "header_count": page.locator(FORM_SYMBOL).count(),
                "buy_panel_count": page.locator(BUY_PANEL).count(),
                "sell_panel_count": page.locator(SELL_PANEL).count(),
                "navigation": _navigation_diagnostics(page),
            },
            ensure_ascii=False, sort_keys=True
        ))
        raise RuntimeError("ORDER_TICKET_HEADER_NOT_RENDERED") from None
    header = _single_visible_locator(page, FORM_SYMBOL, "ORDER_TICKET_HEADER")
    if _normalise(header.inner_text(timeout=3_000)) != _normalise(symbol_name):
        raise RuntimeError("ORDER_TICKET_SYMBOL_MISMATCH")


def _static_ui_label(value: object, max_len: int = 100) -> str:
    """Keep authored labels only; discard labels containing live numeric data."""
    label = _safe_text(value, max_len)
    if re.search(r"[0-9۰-۹]", label):
        return ""
    return label


def _inspect_visible_controls(page) -> list[dict[str, str]]:
    """Collect static control metadata only; never log dynamic text or values."""
    try:
        rows = page.evaluate(
            """() => {
              const root = document.querySelector('[data-cy="order-form-tabular-container"]');
              if (!root) return [];
              const nodes = [...root.querySelectorAll(
                'button, input, select, textarea, [role="button"], [role="tab"], label'
              )];
              return nodes.slice(0, 60).map(el => {
                const label = el.labels && el.labels.length
                  ? [...el.labels].map(x => x.innerText || '').join(' ')
                  : '';
                const tag = (el.tagName || '').toLowerCase();
                const rawButtonText = (el.innerText || el.textContent || '')
                  .replace(/\\s+/g,' ').trim();
                return {
                  tag,
                  type: el.getAttribute('type') || '',
                  data_cy: el.getAttribute('data-cy') || '',
                  name: el.getAttribute('name') || '',
                  placeholder: el.getAttribute('placeholder') || '',
                  aria_label: el.getAttribute('aria-label') || '',
                  button_text: tag === 'button' ? rawButtonText : '',
                  label_text: label,
                  class_name: typeof el.className === 'string' ? el.className : '',
                  disabled: String(!!el.disabled),
                  aria_pressed: el.getAttribute('aria-pressed') || '',
                  aria_selected: el.getAttribute('aria-selected') || ''
                };
              });
            }"""
        )
    except Exception:
        return []

    cleaned: list[dict[str, str]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        tag = _safe_text(row.get("tag"), 16)
        raw_button = _safe_text(row.get("button_text"), 100)
        # Only the three fixed buy-mode labels are needed for this preflight.
        button_text = raw_button if tag == "button" and raw_button in KNOWN_MODES else ""
        cleaned.append({
            "tag": tag,
            "type": _static_ui_label(row.get("type"), 24),
            "data_cy": _static_ui_label(row.get("data_cy"), 80),
            "name": _static_ui_label(row.get("name"), 80),
            "placeholder": _static_ui_label(row.get("placeholder"), 80),
            "aria_label": _static_ui_label(row.get("aria_label"), 80),
            "button_text": button_text,
            "label_text": _static_ui_label(row.get("label_text"), 80),
            "class_name": _static_ui_label(row.get("class_name"), 100),
            "disabled": str(row.get("disabled") == "true").lower(),
            "aria_pressed": _static_ui_label(row.get("aria_pressed"), 24),
            "aria_selected": _static_ui_label(row.get("aria_selected"), 24),
        })
    return cleaned[:60]

def inspect_modes(page, symbol_name: str) -> dict[str, Any]:
    """Click only mode tabs; record visible labels and active state."""
    tabs = page.locator(MODE_TABS)
    if tabs.count() != 3:
        raise RuntimeError("EXPECTED_THREE_BUY_MODES_NOT_FOUND")

    discovered: dict[str, Any] = {}
    seen: set[str] = set()
    for index in range(tabs.count()):
        tab = tabs.nth(index)
        label = _safe_text(tab.inner_text(timeout=3_000), 40)
        mode = next((name for name in KNOWN_MODES if _normalise(name) == _normalise(label)), None)
        if mode is None or mode in seen:
            raise RuntimeError("BUY_MODE_LABELS_AMBIGUOUS")
        seen.add(mode)
        tab.click(timeout=8_000)
        page.wait_for_timeout(300)
        refreshed = page.locator(MODE_TABS)
        current = None
        for candidate_index in range(refreshed.count()):
            candidate = refreshed.nth(candidate_index)
            candidate_label = _safe_text(candidate.inner_text(timeout=2_000), 40)
            if _normalise(candidate_label) == _normalise(mode):
                current = candidate
                break
        if current is None:
            raise RuntimeError("BUY_MODE_TAB_DISAPPEARED")
        active = "active" in str(current.get_attribute("class") or "").split()
        if not active:
            raise RuntimeError("BUY_MODE_SWITCH_NOT_CONFIRMED")
        controls = _inspect_visible_controls(page)
        discovered[mode] = {
            "active": True,
            "controls": controls,
            "price_field_visible": page.locator(PRICE_INPUT).count() == 1
                and page.locator(PRICE_INPUT).first.is_visible(),
            "quantity_field_visible": page.locator(QUANTITY_INPUT).count() == 1
                and page.locator(QUANTITY_INPUT).first.is_visible(),
            "submit_button_visible": page.locator(BUY_SUBMIT).count() == 1
                and page.locator(BUY_SUBMIT).first.is_visible(),
        }
    if seen != set(KNOWN_MODES):
        raise RuntimeError("ONE_OR_MORE_BUY_MODES_MISSING")
    return {
        "symbol": EXPECTED_SYMBOL,
        "modes": discovered,
        "submission_clicked": False,
        "order_mutations": False,
    }


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() != "true":
        print("RESULT=GITHUB_ACTIONS_RUNTIME_REQUIRED")
        return 2
    if os.environ.get("GITHUB_REF", "") != "refs/heads/main":
        print("RESULT=UNTRUSTED_PROBE_BRANCH_BLOCKED")
        return 3
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() != "1":
        print("RESULT=RERUN_BLOCKED")
        return 4
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        print("RESULT=MOFID_READONLY_SECRETS_MISSING")
        return 5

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
                page.set_default_timeout(8_000)
                token = _capture_login(page, username, password)
                print("STAGE=LOGIN_CONFIRMED")
                symbol_name, isin = _resolve_ayar(context, token)
                print("STAGE=AYAR_RESOLVED")
                broker_schema = _probe_broker_schema(context, token, isin)
                print("STAGE=BROKER_SCHEMA_READ")
                print("BROKER_SCHEMA_SAFE_JSON=" + json.dumps(
                    broker_schema, ensure_ascii=False, sort_keys=True
                ))
                print("DCA_POLICY_STATUS=" + str(broker_schema.get("dca_policy_status", "BLOCKED")))
                print("DCA_POLICY_REASON=" + str(broker_schema.get("dca_policy_reason", "POLICY_RESULT_UNAVAILABLE")))
                _open_buy_ticket(page, symbol_name)
                print("STAGE=AYAR_TICKET_OPEN")
                result = inspect_modes(page, symbol_name)
                print("STAGE=THREE_BUY_MODES_INSPECTED")
                result["broker_schema"] = broker_schema
                print("RESULT=AYAR_BUY_MODES_PROBED")
                print("MODE_PROBE_JSON=" + json.dumps(
                    result, ensure_ascii=False, sort_keys=True
                ))
                print("PRIVATE_VALUES_LOGGED=false")
                print("ORDER_SUBMISSION_CLICKED=false")
                return 0
            finally:
                browser.close()
    except Exception as exc:
        safe = re.sub(r"[^A-Z0-9_]+", "_", str(exc).upper()).strip("_")[:100]
        print("RESULT=" + (safe or type(exc).__name__.upper()))
        print("PRIVATE_VALUES_LOGGED=false")
        print("ORDER_SUBMISSION_CLICKED=false")
        return 10


if __name__ == "__main__":
    raise SystemExit(main())
