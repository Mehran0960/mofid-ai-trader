"""Read-only account/API connectivity probe for Mofid.

The token is captured in memory only. Account values, order rows, symbols,
cookies, HTML, and tokens are never printed or persisted. No order endpoint
is submitted to.
"""
from __future__ import annotations

import json
import os
import re
import sys
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

LOGIN_URL = "https://login.emofid.com/Login"
API_BASE = "https://api-mts.orbis.easytrader.ir"
API_HOST = "api-mts.orbis.easytrader.ir"
ALLOWED_HOSTS = {
    "login.emofid.com",
    "easytrader.emofid.com",
    "d.easytrader.ir",
    "easytrader.ir",
    "mobile.emofid.com",
    "onlineplus.mofidonline.com",
}
TRADING_HOSTS = ALLOWED_HOSTS - {"login.emofid.com"}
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


def emit(result: str, message: str, code: int) -> int:
    print(f"RESULT={result}")
    print(f"DETAIL={message}")
    return code


def visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit("MISSING_SECRET", "Required Actions secrets were not supplied.", 2)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # Do not block Service Workers: the trading app may use them
                # for normal, broker-originated API activity.
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                )

                captured: dict[str, str] = {}
                bearer_hosts: set[str] = set()

                def on_request(req) -> None:
                    try:
                        host = (urlparse(req.url).hostname or "").lower()
                        if not (host.endswith("emofid.com") or host.endswith("easytrader.ir")):
                            return
                        # Request.headers may omit security-related headers in
                        # some Playwright versions; all_headers() includes them.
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

                # Attach at context level before the login flow. This catches
                # requests from navigations, pages, and app-created frames.
                context.on("request", on_request)
                page = context.new_page()
                page.set_default_timeout(8_000)

                try:
                    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)
                    page.wait_for_timeout(800)
                except PlaywrightTimeoutError:
                    return emit("LOGIN_PAGE_TIMEOUT", "Could not load the official login page.", 3)

                initial_host = (urlparse(page.url).hostname or "").lower()
                if initial_host not in ALLOWED_HOSTS:
                    return emit("UNEXPECTED_DOMAIN", "Initial redirect was outside the domain allowlist.", 4)

                body = ""
                try:
                    body = (page.locator("body").inner_text(timeout=2_000) or "").lower()
                except Exception:
                    pass

                captcha_sel = (
                    'iframe[src*="captcha" i], [id*="captcha" i], '
                    '[class*="captcha" i], input[name*="captcha" i]'
                )
                if visible(page.locator(captcha_sel)) or any(x in body for x in CHALLENGE_MARKERS):
                    return emit("CHALLENGE_REQUIRED", "Security challenge detected; no bypass attempted.", 5)

                user_box = page.locator(
                    'input[type="text"]:visible, input[type="tel"]:visible, input:not([type]):visible'
                )
                pass_box = page.locator('input[type="password"]:visible')
                if user_box.count() == 0 or not visible(pass_box):
                    return emit("LOGIN_FORM_NOT_FOUND", "Expected username/password fields were not present.", 6)

                # Exactly one login attempt; never retry a rejected password.
                user_box.first.fill(username)
                pass_box.first.fill(password)
                submit = page.get_by_role("button", name=re.compile(r"ورود|login", re.IGNORECASE))
                if not visible(submit):
                    submit = page.locator('button[type="submit"]:visible')
                if not visible(submit):
                    return emit("SUBMIT_CONTROL_NOT_FOUND", "Login submit control was not identified.", 7)

                submit.first.click()
                page.wait_for_timeout(7_000)

                final_host = (urlparse(page.url).hostname or "").lower()
                if final_host not in ALLOWED_HOSTS:
                    return emit("UNEXPECTED_REDIRECT", "Post-login navigation left the allowlist.", 8)

                final_body = ""
                try:
                    final_body = (page.locator("body").inner_text(timeout=2_000) or "").lower()
                except Exception:
                    pass

                otp_box = page.locator(
                    'input[autocomplete="one-time-code"]:visible, '
                    'input[name*="otp" i]:visible, input[name*="code" i]:visible'
                )
                if visible(otp_box) or any(x in final_body for x in OTP_MARKERS):
                    return emit("OTP_REQUIRED", "Broker requested a second verification factor.", 9)

                if final_host == "login.emofid.com" and visible(
                    page.locator('input[type="password"]:visible')
                ):
                    return emit("LOGIN_NOT_CONFIRMED", "Login form remains visible; no retry was attempted.", 10)

                if final_host not in TRADING_HOSTS:
                    return emit("LOGIN_NOT_CONFIRMED", "The page did not reach a known trading application.", 11)

                # Wait for the app's first authenticated API requests.
                for _ in range(20):
                    if captured.get("token"):
                        break
                    page.wait_for_timeout(500)

                if not captured.get("token"):
                    hosts = ",".join(sorted(bearer_hosts)) if bearer_hosts else "none"
                    print(f"APP_HOST={final_host}")
                    print(f"BEARER_HOSTS={hosts}")
                    return emit(
                        "TOKEN_NOT_OBSERVED",
                        "No Bearer token was seen for the expected API host. No private API call was attempted.",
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

                # Playwright's browser-context request API is used instead of
                # requests to remain compatible with the broker's browser-facing gateway.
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
                    symbol_response = request.post(
                        API_BASE + "/symbols/api/symbols/all",
                        data=json.dumps({"hash": "null"}),
                        headers={**headers, "content-type": "application/json"},
                        timeout=10_000,
                    )
                    symbols_status = symbol_response.status
                    if 200 <= symbols_status < 300:
                        symbols = symbol_response.json()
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
                            quote_response = request.post(
                                API_BASE + "/symbols/api/marketdata/v2",
                                data=json.dumps([candidate["symbolIsin"]]),
                                headers={**headers, "content-type": "application/json"},
                                timeout=10_000,
                            )
                            quote_status = quote_response.status
                            quote_data = quote_response.json() if 200 <= quote_status < 300 else None
                            quote_ok = (
                                isinstance(quote_data, list)
                                and any(isinstance(row, dict) and row.get("symbolIsin") == candidate["symbolIsin"] for row in quote_data)
                            )
                        except Exception:
                            quote_ok = False

                # Only boolean health checks are exposed in this public log.
                print(f"MONEY_READ_ONLY={'OK' if money_ok else 'FAILED'} (HTTP {money_status})")
                print(f"ORDERS_READ_ONLY={'OK' if orders_ok else 'FAILED'} (HTTP {orders_status})")
                print(f"SYMBOL_CATALOG_READ_ONLY={'OK' if symbols_ok else 'FAILED'} (HTTP {symbols_status})")
                print(f"QUOTE_READ_ONLY={'OK' if quote_ok else 'FAILED'} (HTTP {quote_status})")

                if money_ok and orders_ok and symbols_ok and quote_ok:
                    return emit(
                        "READ_ONLY_API_OK",
                        "Account endpoints and one market quote passed schema checks; no trading endpoint was called.",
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
        return emit(
            "READ_ONLY_PROBE_ERROR",
            f"Read-only diagnostic failed ({type(exc).__name__}); no order was placed.",
            14,
        )


if __name__ == "__main__":
    sys.exit(main())
