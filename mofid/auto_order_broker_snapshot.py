"""Fresh, private, read-only Mofid session and broker snapshot for auto-orders.

This module logs in through the current EasyTrader UI, keeps the bearer token
only in memory, and reads only catalog, quote, cash and order-book endpoints.
It contains no order-write API and never logs private values.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import re
import time
import unicodedata
from typing import Any, Mapping
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .market_sessions import TEHRAN, classify_instrument, market_state
from .broker_auth import is_authenticated_easytrader_shell
from .offline_order_probe import read_active_offline_order_rows
from .ui_offline_order_submission import open_offline_order_form_with_prefilled_price
from .order_execution import _OPEN_ORDER_STATES, _TERMINAL_ORDER_STATES, MIN_NOTIONAL_RIAL
from .ui_order_reconciliation import classify_order_status
from .order_form_probe import PRICE_INPUT, QUANTITY_INPUT, FORM_SYMBOL, probe_order_forms


APP_URL = "https://d.easytrader.ir/"
API_BASE = "https://api-mts.orbis.easytrader.ir"
USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
SUBMIT_SELECTOR = "#primary_form button"
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'
CLOCK_SELECTOR = "#easy-clock-id"
MAX_QUOTE_AGE_SECONDS = 15
MINIMUM_PARTIAL_SELL_NOTIONAL_RIAL = 5_000_000  # 500,000 toman
PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class BrokerSnapshotError(RuntimeError):
    """Sanitized broker session/snapshot failure; never includes private data."""


@dataclass(frozen=True)
class BrokerInstrument:
    symbol: str
    isin: str
    market_class: str
    metadata: str
    active: bool


def minimum_notional_for_instrument(
    market_class: str,
    metadata: str = "",
    *,
    held_in_portfolio: bool = False,
) -> int:
    """Return the broker-specific floor in rial.

    The user's currently held instruments are treated as eligible for the
    confirmed 100,000-toman buy minimum. Base-market rules remain stricter.
    Unheld ordinary shares retain the standard 500,000-toman minimum.
    """
    description = str(metadata or "").casefold()
    if held_in_portfolio:
        return 1_000_000
    if any(token in description for token in ("بازار پایه", "پایه فرابورس", "base market")):
        return 50_000_000
    explicit_fund = any(
        token in description
        for token in ("صندوق", "etf", "investment fund", "fund unit")
    )
    if explicit_fund or str(market_class).strip().lower() in {
        "extended_fund", "gold_silver"
    }:
        return 1_000_000
    return MIN_NOTIONAL_RIAL


def _normalise_symbol_name(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).translate(PERSIAN_DIGITS)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", "")
    return re.sub(r"\s+", "", text).casefold()


def parse_portfolio_holding_quantities(
    payload: object,
    catalogue_rows: object,
) -> dict[str, int]:
    """Map positive Mofid portfolio asset quantities to unique catalogue ISINs.

    This is total custody quantity only; it never claims that those units are
    currently sellable. Ambiguous symbols or unparseable positive rows fail
    closed instead of being guessed.
    """
    items = payload.get("items") if isinstance(payload, Mapping) else None
    if not isinstance(items, list):
        raise BrokerSnapshotError("PORTFOLIO_PERFORMANCE_SCHEMA_INVALID")
    if not isinstance(catalogue_rows, list):
        raise BrokerSnapshotError("PORTFOLIO_CATALOGUE_SCHEMA_INVALID")
    by_name: dict[str, set[str]] = {}
    for row in catalogue_rows:
        if not isinstance(row, Mapping):
            raise BrokerSnapshotError("PORTFOLIO_CATALOGUE_ROW_INVALID")
        isin = str(row.get("symbolIsin") or "").strip().upper()
        if len(isin) != 12:
            continue
        for key in ("symbolName", "symbolTitle"):
            name = _normalise_symbol_name(row.get(key))
            if name:
                by_name.setdefault(name, set()).add(isin)

    holdings: dict[str, int] = {}
    for row in items:
        if not isinstance(row, Mapping):
            raise BrokerSnapshotError("PORTFOLIO_PERFORMANCE_ROW_INVALID")
        quantity = _number(row.get("asset"))
        if quantity is None:
            continue
        isin = str(row.get("symbolIsin") or row.get("isin") or "").strip().upper()
        if len(isin) != 12:
            symbol = _normalise_symbol_name(row.get("symbolName"))
            matches = by_name.get(symbol, set())
            if len(matches) != 1:
                raise BrokerSnapshotError("PORTFOLIO_SYMBOL_TO_ISIN_NOT_UNIQUE")
            isin = next(iter(matches))
        if isin in holdings:
            raise BrokerSnapshotError("PORTFOLIO_DUPLICATE_ISIN")
        holdings[isin] = quantity
    return holdings


def _number(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number) and number > 0 and number.is_integer():
            return int(number)
        return None
    text = str(value).strip().translate(PERSIAN_DIGITS)
    text = text.replace(",", "").replace("٬", "").replace(" ", "").replace("\u00a0", "")
    try:
        number = float(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isfinite(number) and number > 0 and number.is_integer():
        return int(number)
    return None


def _broker_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "Accept-Language": "fa",
        "Origin": "https://d.easytrader.ir",
        "Referer": APP_URL,
    }


def _visible(page, selector: str) -> bool:
    try:
        locator = page.locator(selector)
        return locator.count() == 1 and locator.first.is_visible()
    except Exception:
        return False


def _page_requires_challenge(page) -> bool:
    selectors = (
        'iframe[src*="captcha" i], [id*="captcha" i], '
        '[class*="captcha" i], input[name*="captcha" i], '
        'input[autocomplete="one-time-code"]:visible, '
        'input[name*="otp" i]:visible, input[name*="code" i]:visible'
    )
    try:
        if page.locator(selectors).count() > 0:
            return True
        body = (page.locator("body").inner_text(timeout=2_000) or "").casefold()
        return any(term in body for term in (
            "کد تایید", "کد تأیید", "کد یکبار مصرف", "کد یک‌بار مصرف",
            "verification code", "one-time code", "captcha",
            "verify you are human", "checking your browser",
        ))
    except Exception:
        return False


def _parse_http_date(headers: Mapping[str, Any]) -> tuple[datetime, int]:
    raw_date = headers.get("date") or headers.get("Date")
    if not isinstance(raw_date, str) or not raw_date.strip():
        raise BrokerSnapshotError("BROKER_QUOTE_HTTP_DATE_MISSING")
    try:
        observed = parsedate_to_datetime(raw_date)
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        observed = observed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise BrokerSnapshotError("BROKER_QUOTE_HTTP_DATE_INVALID") from None
    raw_age = headers.get("age") or headers.get("Age") or "0"
    try:
        age = max(0, int(str(raw_age).strip()))
    except (TypeError, ValueError):
        raise BrokerSnapshotError("BROKER_QUOTE_HTTP_AGE_INVALID") from None
    return observed, age


def parse_market_data_row(
    payload: object,
    *,
    isin: str,
    headers: Mapping[str, Any],
    now: datetime | None = None,
    max_age_seconds: int | None = MAX_QUOTE_AGE_SECONDS,
    minimum_notional_rial: int = MIN_NOTIONAL_RIAL,
) -> dict[str, Any]:
    """Parse one exact instrument quote row with a caller-selected age bound."""
    rows = payload if isinstance(payload, list) else (
        payload.get("marketData") if isinstance(payload, Mapping) else None
    )
    if not isinstance(rows, list):
        raise BrokerSnapshotError("BROKER_MARKETDATA_SCHEMA_INVALID")
    matches = [
        row for row in rows
        if isinstance(row, Mapping)
        and str(row.get("symbolIsin") or "").strip().upper() == isin.upper()
    ]
    if len(matches) != 1:
        raise BrokerSnapshotError("BROKER_MARKETDATA_INSTRUMENT_NOT_UNIQUE")
    row = matches[0]
    low = _number(row.get("lowAllowedPrice"))
    high = _number(row.get("highAllowedPrice"))
    minimum = _number(row.get("minValidBuyVolume"))
    maximum = _number(row.get("maxValidBuyVolume"))
    tick = _number(row.get("priceTickSize"))
    if None in (low, high, minimum, maximum, tick):
        raise BrokerSnapshotError("BROKER_MARKETDATA_LIMITS_INCOMPLETE")
    if high < low or maximum < minimum:
        raise BrokerSnapshotError("BROKER_MARKETDATA_LIMITS_INVALID")
    if (
        isinstance(minimum_notional_rial, bool)
        or not isinstance(minimum_notional_rial, int)
        or minimum_notional_rial <= 0
    ):
        raise BrokerSnapshotError("BROKER_MINIMUM_NOTIONAL_INVALID")
    observed, cache_age = _parse_http_date(headers)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise BrokerSnapshotError("CURRENT_TIMEZONE_INVALID")
    quote_age = (current.astimezone(timezone.utc) - observed).total_seconds() + cache_age
    if quote_age < -2 or (
        max_age_seconds is not None and quote_age > max_age_seconds
    ):
        raise BrokerSnapshotError("BROKER_QUOTE_STALE_OR_FUTURE")
    return {
        "low_allowed_price_rial": low,
        "high_allowed_price_rial": high,
        "min_quantity": minimum,
        "max_quantity": maximum,
        "price_tick_size_rial": tick,
        "minimum_notional_rial": minimum_notional_rial,
        "minimum_partial_sell_notional_rial": MINIMUM_PARTIAL_SELL_NOTIONAL_RIAL,
        "observed_at": observed.isoformat(),
        "quote_age_seconds": max(0, int(quote_age)),
        "broker_reference_buy_price_rial": (
            _number(row.get("bestSellPrice"))
            or _number(row.get("bestAskPrice"))
        ),
        "broker_reference_sell_price_rial": (
            _number(row.get("bestBuyPrice"))
            or _number(row.get("bestBidPrice"))
        ),
    }


def _side(value: object) -> str:
    if isinstance(value, bool):
        return "UNKNOWN"
    text = str(value if value is not None else "").strip().casefold()
    if text in {"0", "buy", "خرید"}:
        return "BUY"
    if text in {"1", "sell", "فروش"}:
        return "SELL"
    return "UNKNOWN"


def _state(row: Mapping[str, Any]) -> str:
    raw = row.get("orderState", row.get("state"))
    try:
        numeric = int(str(raw).strip())
    except (TypeError, ValueError):
        numeric = None
    if numeric in _OPEN_ORDER_STATES:
        return "OPEN"
    if numeric in _TERMINAL_ORDER_STATES:
        status = str(row.get("orderStateStr") or row.get("stateStr") or row.get("status") or "").casefold()
        if any(term in status for term in ("cancel", "لغو", "باطل")):
            return "CANCELLED"
        if any(term in status for term in ("reject", "رد")):
            return "REJECTED"
        if any(term in status for term in ("expire", "منقضی")):
            return "EXPIRED"
        return "FILLED"
    status = (
        row.get("orderStateStr")
        or row.get("stateStr")
        or row.get("statusTitle")
        or row.get("status")
        or ""
    )
    classified = classify_order_status(status)
    if classified == "OPEN":
        return "OPEN"
    if classified == "TERMINAL":
        text = str(status).casefold()
        if any(term in text for term in ("cancel", "لغو", "باطل")):
            return "CANCELLED"
        if any(term in text for term in ("reject", "رد")):
            return "REJECTED"
        if any(term in text for term in ("expire", "منقضی")):
            return "EXPIRED"
        return "FILLED"
    return "UNKNOWN"


def _parse_date(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        result = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if result.tzinfo is None:
            return None
        return result.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        result = parsedate_to_datetime(raw)
        if result.tzinfo is None:
            return None
        return result.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def parse_online_orders(
    payload: object,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Project /core/api/order into a strict narrow order book."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("orders"), list):
        raise BrokerSnapshotError("ONLINE_ORDER_BOOK_SCHEMA_INVALID")
    current = now or datetime.now(timezone.utc)
    today = current.astimezone(TEHRAN).date()
    result: list[dict[str, Any]] = []
    open_count = daily_count = unknown_count = 0

    for item in payload["orders"][:500]:
        if not isinstance(item, Mapping):
            unknown_count += 1
            continue
        row = item.get("order") if isinstance(item.get("order"), Mapping) else item
        order_id = next((row.get(key, item.get(key)) for key in ("orderId", "id", "orderNumber", "orderNo")
                         if row.get(key, item.get(key)) is not None), None)
        isin = next((row.get(key, item.get(key)) for key in ("symbolIsin", "isin")
                     if row.get(key, item.get(key)) is not None), None)
        symbol = next((row.get(key, item.get(key)) for key in ("symbolName", "symbol", "title")
                       if row.get(key, item.get(key)) is not None), None)
        raw_side = next((row.get(key, item.get(key)) for key in ("side", "orderSide")
                         if row.get(key, item.get(key)) is not None), None)
        quantity = next((row.get(key, item.get(key)) for key in ("quantity", "orderQuantity")
                         if row.get(key, item.get(key)) is not None), None)
        filled_quantity = next((row.get(key, item.get(key)) for key in (
            "filledQuantity", "executedQuantity", "tradeQuantity"
        ) if row.get(key, item.get(key)) is not None), None)
        remaining_quantity = next((row.get(key, item.get(key)) for key in (
            "remainingQuantity", "remainQuantity"
        ) if row.get(key, item.get(key)) is not None), None)
        price = next((row.get(key, item.get(key)) for key in ("price", "orderPrice")
                      if row.get(key, item.get(key)) is not None), None)
        status = next((row.get(key, item.get(key)) for key in (
            "orderStateStr", "stateStr", "statusTitle", "status", "orderStatus", "state"
        ) if row.get(key, item.get(key)) is not None), None)
        created_raw = next((row.get(key, item.get(key)) for key in (
            "createDateTime", "createdAt", "orderDate", "date"
        ) if row.get(key, item.get(key)) is not None), None)
        created = _parse_date(created_raw)
        side = _side(raw_side)
        state = _state(row)
        order_id_text = str(order_id or "").strip()
        isin_text = str(isin or "").strip().upper()
        symbol_text = str(symbol or "").strip()
        quantity_value = _number(quantity)
        filled_value = _number(filled_quantity) or 0
        remaining_value = _number(remaining_quantity)
        price_value = _number(price)
        if (
            not order_id_text or not isin_text or len(isin_text) != 12
            or not symbol_text or side == "UNKNOWN"
            or quantity_value is None or price_value is None
            or created is None or state == "UNKNOWN"
        ):
            unknown_count += 1
            continue
        if created.astimezone(TEHRAN).date() == today:
            daily_count += 1
        if state in {"OPEN", "UNKNOWN"}:
            open_count += 1
        result.append({
            "order_id": order_id_text,
            "isin": isin_text,
            "symbol": symbol_text,
            "side": side,
            "state": state,
            "quantity": quantity_value,
            "filled_quantity": filled_value,
            "remaining_quantity": (
                remaining_value if remaining_value is not None
                else max(0, quantity_value - filled_value)
            ),
            "price": price_value,
            "created_at": created.isoformat(),
        })

    if unknown_count:
        raise BrokerSnapshotError("ONLINE_ORDER_BOOK_HAS_UNPARSEABLE_ROWS")
    return {
        "rows": result,
        "open_count": open_count,
        "daily_count": daily_count,
        "verified": True,
    }


def parse_offline_orders(rows: object) -> dict[str, Any]:
    if not isinstance(rows, list):
        raise BrokerSnapshotError("OFFLINE_ORDER_BOOK_SCHEMA_INVALID")
    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise BrokerSnapshotError("OFFLINE_ORDER_BOOK_ROW_INVALID")
        draft_id = str(row.get("draft_id") or "").strip()
        isin = str(row.get("symbol_isin") or "").strip().upper()
        side = _side(row.get("side"))
        price = _number(row.get("price"))
        quantity = _number(row.get("volume"))
        filled_quantity = _number(row.get("volume_done")) or 0
        if not draft_id or not isin or len(isin) != 12 or side == "UNKNOWN":
            raise BrokerSnapshotError("OFFLINE_ORDER_BOOK_IDENTITY_UNCERTAIN")
        if price is None or quantity is None:
            raise BrokerSnapshotError("OFFLINE_ORDER_BOOK_PRICE_OR_VOLUME_UNKNOWN")
        result.append({
            "order_id": draft_id,
            "isin": isin,
            "side": side,
            "state": "OPEN",
            "price": price,
            "quantity": quantity,
            "filled_quantity": filled_quantity,
            "remaining_quantity": max(0, quantity - filled_quantity),
        })
    return {"rows": result, "open_count": len(result), "verified": True}


class MofidBrokerSession:
    """Disposable, one-run authenticated browser session with read-only API access."""

    def __init__(self, username: str, password: str, *, headless: bool = True):
        if not username or not password:
            raise BrokerSnapshotError("MOFID_CREDENTIALS_MISSING")
        self._username = username
        self._password = password
        self._headless = headless
        self._playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self._token: str | None = None
        self._catalogue_cache: list[Mapping[str, Any]] | None = None
        self._portfolio_holdings_cache: dict[str, int] | None = None
        self._stage = "session_init"

    def __enter__(self) -> "MofidBrokerSession":
        try:
            self._stage = "playwright_start"
            self._playwright = sync_playwright().start()
            self._stage = "chrome_launch"
            self.browser = self._playwright.chromium.launch(
                channel="chrome", headless=self._headless
            )
            self._stage = "browser_context_create"
            self.context = self.browser.new_context(
                locale="fa-IR",
                timezone_id="Asia/Tehran",
                viewport={"width": 1600, "height": 1000},
            )
            self._stage = "attach_context_request_listener"
            # Capture authenticated API requests from the whole browser context,
            # including requests initiated by nested app frames during login.
            self.context.on("request", self._capture_authorization)
            self._stage = "page_create"
            self.page = self.context.new_page()
            self.page.set_default_timeout(15_000)
            self._stage = "attach_request_listener"
            self.page.on("request", self._capture_authorization)
            self._stage = "login_flow"
            self._login_once()
            self._stage = "verify_auth_token"
            if not self._token:
                raise BrokerSnapshotError("BROKER_AUTH_TOKEN_NOT_OBSERVED")
            return self
        except BrokerSnapshotError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise BrokerSnapshotError(
                "BROKER_SESSION_START_FAILED_"
                + str(self._stage).upper()[:40]
                + "_" + type(exc).__name__.upper()
            ) from None

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    @property
    def bearer_token(self) -> str:
        if not self._token:
            raise BrokerSnapshotError("BROKER_AUTH_TOKEN_UNAVAILABLE")
        return self._token

    @property
    def broker_request_context(self):
        if self.context is None:
            raise BrokerSnapshotError("BROKER_REQUEST_CONTEXT_UNAVAILABLE")
        return self.context.request

    def close(self) -> None:
        self._token = None
        for item in (self.browser, self._playwright):
            try:
                if item is not None:
                    item.close() if item is self.browser else item.stop()
            except Exception:
                pass
        self.browser = None
        self._playwright = None
        self.context = None
        self.page = None

    def _capture_authorization(self, request) -> None:
        try:
            host = (urlparse(str(request.url)).hostname or "").lower()
            value = str(request.headers.get("authorization") or "")
            if (
                host == "api-mts.orbis.easytrader.ir"
                and value.startswith("Bearer ")
                and len(value) > 500
            ):
                self._token = value[7:]
        except Exception:
            return

    def _confirmed_shell(self) -> bool:
        try:
            # Match the proven account_snapshot.py contract: accept the
            # authenticated side-menu marker when present, otherwise fall back
            # to the HTTPS EasyTrader origin with no active password field.
            if _visible(self.page, SUCCESS_SELECTOR):
                return True
            password_count = self.page.locator('input[type="password"]').count()
            return is_authenticated_easytrader_shell(self.page.url, password_count)
        except Exception:
            return False

    def _wait_for_confirmed_shell(self, timeout_ms: int) -> bool:
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        while True:
            if self._confirmed_shell():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self.page.wait_for_timeout(min(250, max(1, int(remaining * 1000))))

    def _login_once(self) -> None:
        self._stage = "initial_app_navigation"
        try:
            self.page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
        except PlaywrightTimeoutError:
            raise BrokerSnapshotError("BROKER_APP_LOAD_TIMEOUT") from None
        host = (urlparse(self.page.url).hostname or "").lower()
        if host not in {
            "d.easytrader.ir", "easytrader.ir",
            "login.emofid.com", "easytrader.emofid.com",
        }:
            raise BrokerSnapshotError("BROKER_LOGIN_LEFT_ALLOWED_DOMAIN")
        self._stage = "initial_auth_detection"
        if not self._confirmed_shell():
            self._stage = "login_form_wait"
            if _page_requires_challenge(self.page):
                raise BrokerSnapshotError("BROKER_SECOND_FACTOR_OR_CHALLENGE_REQUIRED")
            user = self.page.locator(USER_SELECTOR)
            password = self.page.locator(PASSWORD_SELECTOR)
            try:
                user.wait_for(state="visible", timeout=20_000)
                password.wait_for(state="visible", timeout=5_000)
            except PlaywrightTimeoutError:
                raise BrokerSnapshotError("BROKER_CURRENT_LOGIN_FORM_NOT_FOUND") from None
            submit = self.page.locator(SUBMIT_SELECTOR)
            if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
                raise BrokerSnapshotError("BROKER_LOGIN_SUBMIT_CONTROL_NOT_UNIQUE")
            user.fill(self._username)
            password.fill(self._password)
            self._stage = "login_submit"
            submit.first.click()
            self._username = ""
            self._password = ""
            if not self._wait_for_confirmed_shell(30_000):
                if _page_requires_challenge(self.page):
                    raise BrokerSnapshotError("BROKER_SECOND_FACTOR_OR_CHALLENGE_REQUIRED") from None
                raise BrokerSnapshotError("BROKER_LOGIN_NOT_CONFIRMED") from None
        self._stage = "authenticated_app_reload"
        try:
            self.page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
        except PlaywrightTimeoutError:
            raise BrokerSnapshotError("BROKER_SESSION_RELOAD_NOT_CONFIRMED") from None
        if not self._wait_for_confirmed_shell(20_000):
            raise BrokerSnapshotError("BROKER_SESSION_NOT_CONFIRMED_AFTER_RELOAD")

        # Reuse the proven read-only portfolio tab probe. It waits for the
        # actual holdings grid to render, which triggers the lazy account API
        # request. Raw table values remain transient in this local variable:
        # they are never logged or persisted by this session.
        self._stage = "portfolio_grid_activation"
        from .account_snapshot import collect_portfolio_structure
        portfolio_structure = collect_portfolio_structure(self.page)

        # The holdings grid is a useful trigger for the lazy private API call,
        # but it is not itself a prerequisite when an authenticated Mofid token
        # has already been observed on this session. A transient DOM timeout
        # must not discard a valid read-only API session.
        if not self._token and portfolio_structure.get("available") is not True:
            self._stage = "portfolio_grid_activation_retry"
            try:
                tab = self.page.locator('li[data-cy="portfolio-menu-icon"]')
                if tab.count() == 1 and tab.first.is_visible():
                    # Navigation-only click. It cannot submit, edit or cancel an order.
                    tab.first.evaluate("(element) => element.click()")
                    self.page.wait_for_timeout(1_500)
            except Exception:
                pass

        self._stage = "portfolio_api_token_wait"
        token_deadline = time.monotonic() + (15.0 if not self._token else 0.0)
        while not self._token and time.monotonic() < token_deadline:
            self.page.wait_for_timeout(250)
        if not self._token:
            reason = str(portfolio_structure.get("error_code") or "GRID_NOT_AVAILABLE")
            raise BrokerSnapshotError(
                "BROKER_AUTH_TOKEN_NOT_OBSERVED_AFTER_PORTFOLIO_TAB_" + reason[:40]
            )

    def _request_headers(self) -> dict[str, str]:
        if not self._token:
            raise BrokerSnapshotError("BROKER_AUTH_TOKEN_UNAVAILABLE")
        return _broker_headers(self._token)

    def _all_catalogue_rows(self) -> list[Mapping[str, Any]]:
        if self._catalogue_cache is not None:
            return self._catalogue_cache
        response = self.context.request.post(
            API_BASE + "/symbols/api/symbols/all",
            data=json.dumps({"hash": "null"}),
            headers={**self._request_headers(), "Content-Type": "application/json"},
            timeout=15_000,
        )
        if int(response.status) != 200:
            raise BrokerSnapshotError("BROKER_CATALOGUE_HTTP_" + str(response.status))
        payload = response.json()
        rows = payload.get("symbols") if isinstance(payload, Mapping) else None
        if not isinstance(rows, list) or not rows or any(not isinstance(row, Mapping) for row in rows):
            raise BrokerSnapshotError("BROKER_CATALOGUE_SCHEMA_INVALID")
        self._catalogue_cache = list(rows)
        return self._catalogue_cache

    def catalogue_rows(self) -> list[dict[str, Any]]:
        """Return broker catalogue rows for strict visible order-book reconciliation."""
        return [dict(row) for row in self._all_catalogue_rows()]

    def _catalogue_instrument(self, isin: str) -> BrokerInstrument:
        rows = self._all_catalogue_rows()
        matches = [
            row for row in rows
            if str(row.get("symbolIsin") or "").strip().upper() == isin.upper()
        ]
        if len(matches) != 1:
            raise BrokerSnapshotError("BROKER_ISIN_NOT_UNIQUE_IN_CATALOGUE")
        row = matches[0]
        symbol = str(row.get("symbolName") or row.get("symbolTitle") or "").strip()
        active = row.get("isActive") is True
        metadata = " ".join(
            str(row.get(key)).strip()
            for key in (
                "marketName", "marketType", "boardName", "symbolType",
                "instrumentType", "groupName", "category", "industryName",
            )
            if isinstance(row.get(key), (str, int, float)) and str(row.get(key)).strip()
        )
        if not symbol:
            raise BrokerSnapshotError("BROKER_SYMBOL_NAME_MISSING")
        market_class = classify_instrument(symbol, metadata)
        return BrokerInstrument(
            symbol=symbol,
            isin=isin.upper(),
            market_class=market_class,
            metadata=metadata,
            active=active,
        )

    def _portfolio_holdings(self, *, refresh: bool = False) -> dict[str, int]:
        if self._portfolio_holdings_cache is not None and not refresh:
            return dict(self._portfolio_holdings_cache)
        response = self.context.request.get(
            API_BASE + "/assetmodule/api/performance",
            headers=self._request_headers(),
            timeout=15_000,
        )
        if int(response.status) != 200:
            raise BrokerSnapshotError("BROKER_PORTFOLIO_HTTP_" + str(response.status))
        try:
            payload = response.json()
        except Exception:
            raise BrokerSnapshotError("BROKER_PORTFOLIO_JSON_INVALID") from None
        holdings = parse_portfolio_holding_quantities(
            payload, self._all_catalogue_rows()
        )
        self._portfolio_holdings_cache = holdings
        return dict(holdings)

    def _market_limits(
        self,
        instrument: BrokerInstrument,
        *,
        max_age_seconds: int | None = MAX_QUOTE_AGE_SECONDS,
        held_in_portfolio: bool = False,
    ) -> dict[str, Any]:
        response = self.context.request.post(
            API_BASE + "/symbols/api/marketdata/v2",
            data=json.dumps([instrument.isin]),
            headers={**self._request_headers(), "Content-Type": "application/json"},
            timeout=15_000,
        )
        if int(response.status) != 200:
            raise BrokerSnapshotError("BROKER_MARKETDATA_HTTP_" + str(response.status))
        return parse_market_data_row(
            response.json(),
            isin=instrument.isin,
            headers=response.headers,
            max_age_seconds=max_age_seconds,
            minimum_notional_rial=minimum_notional_for_instrument(
                instrument.market_class,
                instrument.metadata,
                held_in_portfolio=held_in_portfolio,
            ),
        )

    def _money(self) -> dict[str, Any]:
        response = self.context.request.get(
            API_BASE + "/easy/api/money",
            headers=self._request_headers(),
            timeout=15_000,
        )
        if int(response.status) != 200:
            raise BrokerSnapshotError("BROKER_MONEY_HTTP_" + str(response.status))
        payload = response.json()
        if not isinstance(payload, Mapping):
            raise BrokerSnapshotError("BROKER_MONEY_SCHEMA_INVALID")
        buying_power = _number(payload.get("buyPowerT0")) or _number(payload.get("t0"))
        if buying_power is None:
            raise BrokerSnapshotError("BROKER_BUYING_POWER_T0_UNAVAILABLE")
        return {
            "buying_power_rial": buying_power,
            "available_cash_toman": buying_power / 10.0,
        }

    def _online_order_book(self, now: datetime | None = None) -> dict[str, Any]:
        response = self.context.request.get(
            API_BASE + "/core/api/order",
            headers=self._request_headers(),
            timeout=15_000,
        )
        if int(response.status) != 200:
            raise BrokerSnapshotError("ONLINE_ORDER_BOOK_HTTP_" + str(response.status))
        return parse_online_orders(response.json(), now=now)

    def _offline_order_book(self) -> dict[str, Any]:
        rows = read_active_offline_order_rows(self.context.request, self._token)
        return parse_offline_orders(rows)

    def offline_order_rows(self) -> list[dict[str, Any]]:
        """Return strict active offline-order rows for baseline and reconciliation."""
        if not self._token:
            raise BrokerSnapshotError("BROKER_AUTH_TOKEN_UNAVAILABLE")
        rows = read_active_offline_order_rows(self.context.request, self._token)
        if not isinstance(rows, list):
            raise BrokerSnapshotError("OFFLINE_ORDER_BOOK_SCHEMA_INVALID")
        return [dict(row) for row in rows if isinstance(row, Mapping)]

    def online_order_book_report(self) -> dict[str, Any]:
        """Adapt the private API order book to the online executor's strict schema."""
        report = self._online_order_book()
        rows = []
        for row in report["rows"]:
            rows.append({
                "order_id": row["order_id"],
                "isin": row["isin"],
                "side": row["side"],
                "state": "OPEN" if row["state"] == "OPEN" else "TERMINAL",
                "price": row["price"],
                "quantity": row["quantity"],
            })
        return {"status": "ORDER_BOOK_READY", "unknown_count": 0, "rows": rows}

    def inspect_channels(self, symbol: str) -> list[str]:
        report = probe_order_forms(self.page, symbol=symbol)
        if not report.symbol_selected:
            raise BrokerSnapshotError("BROKER_ORDER_FORM_SYMBOL_SELECTION_FAILED")
        channels: list[str] = []
        if (
            report.buy_form_ready
            and report.sell_form_ready
            and report.online_buy_mode_confirmed
            and report.online_sell_mode_confirmed
        ):
            channels.append("online")
        for diagnostic in report.offline_toggle_diagnostics:
            if (
                diagnostic.get("status") == "TOGGLED_FOR_INSPECTION"
                and "active" in diagnostic.get("after_class", "").split()
            ):
                if "offline" not in channels:
                    channels.append("offline")
        if not channels:
            raise BrokerSnapshotError("BROKER_ORDER_CHANNELS_NOT_VERIFIED")
        return channels

    def snapshot(
        self,
        isin: str,
        *,
        side: str = "BUY",
        now: datetime | None = None,
        inspect_ui: bool = True,
    ) -> dict[str, Any]:
        """Produce a fresh broker snapshot; never claims a channel without UI proof."""
        instrument = self._catalogue_instrument(isin)
        if not instrument.active:
            raise BrokerSnapshotError("BROKER_INSTRUMENT_NOT_ACTIVE")
        side = str(side).strip().upper()
        if side not in {"BUY", "SELL"}:
            raise BrokerSnapshotError("ORDER_SIDE_INVALID")
        current = now or datetime.now(timezone.utc)
        instrument_state = market_state(instrument.market_class, current)
        quote_age_limit = (
            None if instrument_state == "CLOSED" else MAX_QUOTE_AGE_SECONDS
        )
        portfolio_holdings = self._portfolio_holdings()
        holding_quantity = portfolio_holdings.get(instrument.isin)
        held_in_portfolio = isinstance(holding_quantity, int) and holding_quantity > 0
        quote = self._market_limits(
            instrument,
            max_age_seconds=quote_age_limit,
            held_in_portfolio=held_in_portfolio,
        )
        money = self._money()
        online = self._online_order_book(now=now)
        offline = self._offline_order_book()
        all_rows = online["rows"] + offline["rows"]
        supported_channels = self.inspect_channels(instrument.symbol) if inspect_ui else []
        prefilled_price = None
        if inspect_ui and "offline" in supported_channels:
            try:
                _submit_selector, prefilled_price = open_offline_order_form_with_prefilled_price(
                    self.page,
                    side=side,
                    symbol_name=instrument.symbol,
                    timeout_ms=10_000,
                )
            except Exception:
                prefilled_price = None
            finally:
                try:
                    self.page.keyboard.press("Escape")
                except Exception:
                    pass
        return {
            "authenticated": True,
            "instrument_verified": True,
            "instrument_active": instrument.active,
            "symbol": instrument.symbol,
            "isin": instrument.isin,
            "market_class": instrument.market_class,
            "observed_at": quote["observed_at"],
            "quote_age_seconds": quote["quote_age_seconds"],
            "market_state": instrument_state,
            "supported_channels": supported_channels,
            "low_allowed_price_rial": quote["low_allowed_price_rial"],
            "high_allowed_price_rial": quote["high_allowed_price_rial"],
            "price_tick_size_rial": quote["price_tick_size_rial"],
            "min_quantity": quote["min_quantity"],
            "max_quantity": quote["max_quantity"],
            "minimum_notional_rial": quote["minimum_notional_rial"],
            "minimum_partial_sell_notional_rial": quote["minimum_partial_sell_notional_rial"],
            "held_in_portfolio": held_in_portfolio,
            "total_holding_quantity": holding_quantity,
            "broker_reference_buy_price_rial": quote["broker_reference_buy_price_rial"],
            "broker_reference_sell_price_rial": quote["broker_reference_sell_price_rial"],
            "broker_prefilled_price_rial": prefilled_price,
            "available_cash_toman": money["available_cash_toman"],
            "open_order_count": online["open_count"] + offline["open_count"],
            "daily_orders_count": online["daily_count"] + offline["open_count"],
            "active_orders": all_rows,
            "online_order_book_verified": online["verified"],
            "offline_order_book_verified": offline["verified"],
            "sellable_quantity": None,
        }

    def _offline_ticket_matches_plan(self, plan: Any) -> bool:
        """Verify the prepared ticket in-place; never change its price or side."""
        try:
            side = str(getattr(plan, "side", "") or "").strip().lower()
            if side not in {"buy", "sell"} or self.page is None:
                return False
            tabs = self.page.locator(f"button.order-form-{side}-tab")
            offline_tabs = []
            for index in range(tabs.count()):
                item = tabs.nth(index)
                if (
                    item.is_visible()
                    and (item.inner_text(timeout=1_000) or "").strip() == "آفلاین"
                ):
                    offline_tabs.append(item)
            if len(offline_tabs) != 1:
                return False
            if "active" not in str(offline_tabs[0].get_attribute("class") or "").split():
                return False
            header = self.page.locator(FORM_SYMBOL)
            price = self.page.locator(PRICE_INPUT)
            quantity = self.page.locator(QUANTITY_INPUT)
            if any(
                locator.count() != 1 or not locator.first.is_visible()
                for locator in (header, price, quantity)
            ):
                return False
            if str(plan.symbol).strip() not in (header.first.inner_text(timeout=1_000) or "").strip():
                return False
            return (
                _number(price.first.input_value()) == int(plan.price_rial)
                and _number(quantity.first.input_value()) == int(plan.quantity)
            )
        except Exception:
            return False

    def revalidate(self, plan: Any) -> bool:
        """Re-read account books and validate the actual broker order ticket."""
        try:
            instrument = self._catalogue_instrument(str(plan.isin))
            if not instrument.active or instrument.symbol != str(plan.symbol):
                return False
            current = datetime.now(timezone.utc)
            state = market_state(instrument.market_class, current)
            channel = str(getattr(plan, "channel", "") or "").strip().lower()
            side = str(getattr(plan, "side", "") or "").strip().upper()
            if channel == "offline":
                if state != "CLOSED" or not self._offline_ticket_matches_plan(plan):
                    return False
                quote_age_limit = None
            elif channel == "online":
                if state != "OPEN":
                    return False
                quote_age_limit = MAX_QUOTE_AGE_SECONDS
            else:
                return False
            portfolio_holdings = self._portfolio_holdings(refresh=True)
            holding_quantity = portfolio_holdings.get(instrument.isin)
            held_in_portfolio = isinstance(holding_quantity, int) and holding_quantity > 0
            quote = self._market_limits(
                instrument,
                max_age_seconds=quote_age_limit,
                held_in_portfolio=held_in_portfolio,
            )
            money = self._money()
            online = self._online_order_book(now=current)
            offline = self._offline_order_book()
            if (
                (
                    quote_age_limit is not None
                    and quote["quote_age_seconds"] > quote_age_limit
                )
                or quote["low_allowed_price_rial"] > int(plan.price_rial)
                or quote["high_allowed_price_rial"] < int(plan.price_rial)
                or int(plan.price_rial) % quote["price_tick_size_rial"] != 0
                or int(plan.quantity) < quote["min_quantity"]
                or int(plan.quantity) > quote["max_quantity"]
                or int(plan.price_rial) * int(plan.quantity) < quote["minimum_notional_rial"]
            ):
                return False
            active_rows = online["rows"] + offline["rows"]
            if any(
                row.get("isin") == instrument.isin and row.get("state") in {
                    "OPEN", "PARTIALLY_FILLED", "SUBMITTING", "UNKNOWN"
                }
                for row in active_rows
            ):
                return False
            if len(active_rows) >= int(plan.max_open_orders):
                return False
            daily_count = online["daily_count"] + offline["open_count"]
            if daily_count >= int(plan.max_orders_per_day):
                return False
            notional_toman = int(plan.price_rial) * int(plan.quantity) / 10.0
            if notional_toman > int(plan.max_order_value_toman):
                return False
            if side == "BUY":
                reserve_factor = 1.0 - float(plan.cash_reserve_pct) / 100.0
                fee_factor = 1.0 + float(plan.fee_buffer_pct) / 100.0
                required_toman = notional_toman * fee_factor
                if required_toman > money["available_cash_toman"] * reserve_factor:
                    return False
            elif side == "SELL":
                # The performance API reports total custody, not free-to-sell
                # quantity after T+ settlement and open sell orders.
                return False
            else:
                return False
            return True
        except Exception:
            return False
