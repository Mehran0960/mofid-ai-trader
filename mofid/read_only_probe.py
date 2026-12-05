"""Read-only account/API connectivity probe for Mofid EasyTrader.

Starts from the trading app so the broker can establish its own OIDC state.
Credentials and any short-lived bearer token stay in process memory only.
No account data is printed or persisted. No order API is called.
"""
from __future__ import annotations

import json
import os
import re
import sys
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

APP_URL = "https://d.easytrader.ir/"
API_BASE = "https://api-mts.orbis.easytrader.ir"
API_HOST = "api-mts.orbis.easytrader.ir"
ALLOWED_HOSTS = {
    "d.easytrader.ir",
    "login.emofid.com",
    "easytrader.emofid.com",
    "easytrader.ir",
    "mobile.emofid.com",
    "onlineplus.mofidonline.com",
    API_HOST,
}
APP_HOSTS = ALLOWED_HOSTS - {"login.emofid.com", API_HOST}
OTP_MARKERS = (
    "کد تایید", "کد تأیید", "کد یکبار مصرف", "کد یک‌بار مصرف",
    "رمز یکبار مصرف", "رمز یک‌بارمصرف", "کد پیامک",
    "one-time code", "verification code",
)
CHALLENGE_MARKERS = (
    "verify you are human", "checking your browser", "captcha",
    "تأیید امنیتی", "تایید امنیتی",
)
AUTH_RE = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'


def emit(result: str, message: str, code: int) -> int:
    print(f"RESULT={result}")
    print(f"DETAIL={message}")
    return code


def is_visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def body_text(page) -> str:
    try:
        return (page.locator("body").inner_text(timeout=2_000) or "").lower()
    except Exception:
        return ""


def has_security_challenge(page) -> bool:
    selector = (
        'iframe[src*="captcha" i], [id*="captcha" i], '
        '[class*="captcha" i], input[name*="captcha" i]'
    )
    text = body_text(page)
    return is_visible(page.locator(selector)) or any(
        marker in text for marker in CHALLENGE_MARKERS
    )


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit("MISSING_SECRET", "Required Actions secrets were not supplied.", 2)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # Keep the broker's own service workers enabled.
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                captured: dict[str, str] = {}
                bearer_hosts: set[str] = set()

                def on_request(req) -> None:
                    try:
                        host = (urlparse(req.url).hostname or "").lower()
                        if not (host.endswith("emofid.com") or host.endswith("easytrader.ir")):
                            return
                        try:
                            request_headers = req.all_headers()
                        except Exception:
                            request_headers = req.headers or {}
                        auth = request_headers.get("authorization", "")
                        match = AUTH_RE.match(auth.strip())
                        if match and len(match.group(1)) > 64:
                            bearer_hosts.add(host)
                            if host == API_HOST and not captured.get("token"):
                                captured["token"] = match.group(1)
                    except Exception:
                        return

                # Register before navigation so app bootstrap requests are observed.
                context.on("request", on_request)
                page = context.new_page()
                page.set_default_timeout(12_000)

                try:
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
                except PlaywrightTimeoutError:
                    return emit("APP_PAGE_TIMEOUT", "Could not load the EasyTrader application.", 3)

                current_host = (urlparse(page.url).hostname or "").lower()
                if current_host not in ALLOWED_HOSTS:
                    return emit("UNEXPECTED_DOMAIN", "Initial navigation left the broker domain allowlist.", 4)

                # If already on the broker's sign-in page, fill its documented
                # form selectors. Do not retry if the first attempt fails.
                user_field = page.locator("#user-name")
                pass_field = page.locator("#password")

                if is_visible(pass_field) and user_field.count() > 0:
                    if has_security_challenge(page):
                        return emit("CHALLENGE_REQUIRED", "A security challenge was detected; no bypass was attempted.", 5)

                    user_field.fill(username)
                    pass_field.fill(password)
                    submit = page.locator("#primary_form button")
                    if not is_visible(submit):
                        return emit("LOGIN_FORM_NOT_FOUND", "The expected broker login submit control was not present.", 6)

                    submit.first.click()
                    # Give the OIDC return flow time to navigate, then verify
                    # the browser is actually back on the trading application.
                    page.wait_for_timeout(6_000)
                    final_host = (urlparse(page.url).hostname or "").lower()
                    text = body_text(page)
                    otp_field = page.locator(
                        'input[autocomplete="one-time-code"]:visible, '
                        'input[name*="otp" i]:visible, input[name*="code" i]:visible'
                    )
                    if is_visible(otp_field) or any(x in text for x in OTP_MARKERS):
                        return emit("OTP_REQUIRED", "The broker requested a second verification factor.", 7)
                    if has_security_challenge(page):
                        return emit("CHALLENGE_REQUIRED", "A security challenge appeared; no bypass was attempted.", 8)
                    if final_host not in APP_HOSTS:
                        return emit(
                            "LOGIN_NOT_CONFIRMED",
                            "The browser did not return to the EasyTrader application domain after the single login attempt.",
                            9,
                        )
                    try:
                        page.locator(SUCCESS_SELECTOR).first.wait_for(
                            state="visible", timeout=15_000
                        )
                    except PlaywrightTimeoutError:
                        return emit(
                            "APP_MARKER_NOT_FOUND",
                            "The trading application loaded but its authenticated main-menu marker was not visible.",
                            10,
                        )
                else:
                    # If the app opened without a visible login form, accept it
                    # only when navigation is already on an application host
                    # and the authenticated menu marker appears.
                    final_host = (urlparse(page.url).hostname or "").lower()
                    if final_host not in APP_HOSTS:
                        try:
                            page.locator("#password").wait_for(state="visible", timeout=10_000)
                        except PlaywrightTimeoutError:
                            return emit(
                                "LOGIN_FORM_NOT_FOUND",
                                "Neither the expected login form nor the trading app domain appeared.",
                                11,
                            )
                        return emit(
                            "LOGIN_FORM_NOT_READY",
                            "The login form appeared late; the probe stopped without submitting credentials.",
                            12,
                        )
                    try:
                        page.locator(SUCCESS_SELECTOR).first.wait_for(
                            state="visible", timeout=20_000
                        )
                    except PlaywrightTimeoutError:
                        return emit(
                            "APP_MARKER_NOT_FOUND",
                            "The trading application was reached but the authenticated main-menu marker was not found.",
                            13,
                        )

                # At this point the actual app marker is visible; wait for its
                # normal authenticated API traffic without printing any values.
                for _ in range(24):
                    if captured.get("token"):
                        break
                    page.wait_for_timeout(500)

                if not captured.get("token"):
                    hosts = ",".join(sorted(bearer_hosts)) if bearer_hosts else "none"
                    print(f"APP_HOST={(urlparse(page.url).hostname or '').lower()}")
                    print(f"BEARER_HOSTS={hosts}")
                    return emit(
                        "TOKEN_NOT_OBSERVED",
                        "The authenticated app marker appeared, but no Bearer token for the expected API host was observed.",
                        12,
                    )

                token = captured["token"]
                headers = {
                    "authorization": f"Bearer {token}",
                    "accept": "application/json, text/plain, */*",
                    "accept-language": "fa",
                    "origin": "https://d.easytrader.ir",
                    "referer": "https://d.easytrader.ir/",
                }

                # Playwright's browser-context request API only; no requests
                # library fallback and no order-submit endpoint.
                request = context.request

                def get_json(path: str):
                    response = request.get(
                        API_BASE + path, headers=headers, timeout=10_000
                    )
                    if not (200 <= response.status < 300):
                        return response.status, None
                    try:
                        return response.status, response.json()
                    except Exception:
                        return response.status, None

                money_status, money = get_json("/easy/api/money")
                orders_status, orders = get_json("/core/api/order")

                symbols_status = 0
                symbols = None
                try:
                    response = request.post(
                        API_BASE + "/symbols/api/symbols/all",
                        data=json.dumps({"hash": "null"}),
                        headers={**headers, "content-type": "application/json"},
                        timeout=10_000,
                    )
                    symbols_status = response.status
                    if 200 <= symbols_status < 300:
                        symbols = response.json()
                except Exception:
                    symbols = None

                money_ok = (
                    isinstance(money, dict)
                    and any(isinstance(money.get(k), (int, float)) for k in ("buyPowerT0", "t0"))
                )
                orders_ok = isinstance(orders, dict) and isinstance(orders.get("orders"), list)
                symbol_rows = symbols.get("symbols") if isinstance(symbols, dict) else None
                symbols_ok = isinstance(symbol_rows, list) and len(symbol_rows) > 0

                quote_ok = False
                quote_status = 0
                if symbols_ok:
                    candidate = next(
                        (row for row in symbol_rows if isinstance(row, dict) and row.get("symbolIsin")),
                        None,
                    )
                    if candidate:
                        try:
                            response = request.post(
                                API_BASE + "/symbols/api/marketdata/v2",
                                data=json.dumps([candidate["symbolIsin"]]),
                                headers={**headers, "content-type": "application/json"},
                                timeout=10_000,
                            )
                            quote_status = response.status
                            quote_data = response.json() if 200 <= response.status < 300 else None
                            quote_ok = (
                                isinstance(quote_data, list)
                                and any(
                                    isinstance(row, dict)
                                    and row.get("symbolIsin") == candidate["symbolIsin"]
                                    for row in quote_data
                                )
                            )
                        except Exception:
                            quote_ok = False

                # Only booleans and status codes are written to public logs.
                print(f"MONEY_READ_ONLY={'OK' if money_ok else 'FAILED'} (HTTP {money_status})")
                print(f"ORDERS_READ_ONLY={'OK' if orders_ok else 'FAILED'} (HTTP {orders_status})")
                print(f"SYMBOL_CATALOG_READ_ONLY={'OK' if symbols_ok else 'FAILED'} (HTTP {symbols_status})")
                print(f"QUOTE_READ_ONLY={'OK' if quote_ok else 'FAILED'} (HTTP {quote_status})")

                if money_ok and orders_ok and symbols_ok and quote_ok:
                    return emit(
                        "READ_ONLY_API_OK",
                        "Read-only account endpoints and one market quote passed schema checks; no trading endpoint was called.",
                        0,
                    )
                return emit(
                    "READ_ONLY_API_PARTIAL",
                    "At least one read-only endpoint failed or returned an unexpected schema. Live orders remain disabled.",
                    13,
                )
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        # Never print exception details: they may contain private URLs or data.
        return emit(
            "READ_ONLY_PROBE_ERROR",
            f"Read-only diagnostic failed ({type(exc).__name__}); no order was placed.",
            14,
        )


if __name__ == "__main__":
    sys.exit(main())
