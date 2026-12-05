"""One-shot Mofid EasyTrader UI login check (no API, no trading).

Uses the verified login selectors from the MIT-licensed
Mahdi-mghs/AutoBuy-MofidBroker project, but intentionally does not import
or execute any of its order-placement code.

Only boolean state and the final public hostname are logged. No account data,
page text, screenshots, cookies, credentials, or session state are saved.
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

APP_URL = "https://d.easytrader.ir/"
ALLOWED_HOSTS = {
    "d.easytrader.ir",
    "login.emofid.com",
    "easytrader.emofid.com",
}
USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
SUBMIT_SELECTOR = "#primary_form button"
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'
CLOCK_SELECTOR = "#easy-clock-id"

OTP_TEXT = (
    "کد تایید", "کد تأیید", "کد یکبار مصرف", "کد یک‌بار مصرف",
    "رمز یکبار مصرف", "رمز یک‌بارمصرف", "کد پیامک",
    "one-time code", "verification code",
)
CHALLENGE_TEXT = (
    "verify you are human", "checking your browser", "captcha",
    "تأیید امنیتی", "تایید امنیتی",
)


def emit(result: str, detail: str, code: int) -> int:
    print(f"RESULT={result}")
    print(f"DETAIL={detail}")
    return code


def visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def safe_page_text(page) -> str:
    try:
        return (page.locator("body").inner_text(timeout=2_000) or "").lower()
    except Exception:
        return ""


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit("MISSING_SECRET", "The required GitHub Actions secrets were not supplied.", 2)

    try:
        with sync_playwright() as p:
            # The source project uses the installed Google Chrome channel,
            # a 1600x1000 viewport, and a fresh disposable browser context.
            browser = p.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context(
                    ignore_https_errors=True,
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                page = context.new_page()
                page.set_default_timeout(15_000)

                try:
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
                except PlaywrightTimeoutError:
                    return emit("APP_PAGE_TIMEOUT", "EasyTrader did not finish loading.", 3)

                initial_host = (urlparse(page.url).hostname or "").lower()
                if initial_host not in ALLOWED_HOSTS:
                    return emit("UNEXPECTED_DOMAIN", "Initial navigation left the broker-domain allowlist.", 4)

                # If an unexpected human-verification challenge appears, stop.
                body = safe_page_text(page)
                challenge_selector = (
                    'iframe[src*="captcha" i], [id*="captcha" i], '
                    '[class*="captcha" i], input[name*="captcha" i]'
                )
                if visible(page.locator(challenge_selector)) or any(
                    phrase in body for phrase in CHALLENGE_TEXT
                ):
                    return emit("CHALLENGE_REQUIRED", "A security challenge appeared; no bypass was attempted.", 5)

                user_field = page.locator(USER_SELECTOR)
                password_field = page.locator(PASSWORD_SELECTOR)

                # A fresh Actions runner should not have a prior browser login.
                # If the selectors are not visible, do not guess at other fields.
                try:
                    user_field.wait_for(state="visible", timeout=20_000)
                    password_field.wait_for(state="visible", timeout=5_000)
                except PlaywrightTimeoutError:
                    already_authenticated = (
                        visible(page.locator(SUCCESS_SELECTOR))
                        and visible(page.locator(CLOCK_SELECTOR))
                    )
                    if already_authenticated:
                        return emit(
                            "UI_SESSION_ALREADY_ACTIVE",
                            "The main menu and broker clock are visible without a login form.",
                            0,
                        )
                    return emit(
                        "KNOWN_LOGIN_FORM_NOT_FOUND",
                        "The verified login selectors were not visible; no credentials were submitted.",
                        6,
                    )

                # Exactly one attempt using the source project's exact selectors.
                user_field.fill(username)
                password_field.fill(password)
                submit = page.locator(SUBMIT_SELECTOR)
                if not visible(submit):
                    return emit("LOGIN_SUBMIT_NOT_FOUND", "The verified login submit control was not visible.", 7)
                submit.first.click()

                # The source project uses this main-menu item as its success marker.
                try:
                    page.locator(SUCCESS_SELECTOR).first.wait_for(
                        state="visible", timeout=30_000
                    )
                except PlaywrightTimeoutError:
                    body = safe_page_text(page)
                    otp_selector = (
                        'input[autocomplete="one-time-code"]:visible, '
                        'input[name*="otp" i]:visible, input[name*="code" i]:visible'
                    )
                    if visible(page.locator(otp_selector)) or any(
                        phrase in body for phrase in OTP_TEXT
                    ):
                        return emit("OTP_REQUIRED", "The broker requested a second verification factor.", 8)
                    if visible(page.locator(challenge_selector)) or any(
                        phrase in body for phrase in CHALLENGE_TEXT
                    ):
                        return emit("CHALLENGE_REQUIRED", "A security challenge appeared; no bypass was attempted.", 9)
                    return emit(
                        "LOGIN_MARKER_NOT_FOUND",
                        "The main-menu success marker did not appear after one login attempt.",
                        10,
                    )

                # The source selector may be rendered in the SSO return page.
                # Reload EasyTrader in the SAME temporary context to verify the
                # authenticated UI session actually returns to the trading app.
                try:
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
                    page.locator(SUCCESS_SELECTOR).first.wait_for(
                        state="visible", timeout=20_000
                    )
                    page.locator(CLOCK_SELECTOR).first.wait_for(
                        state="visible", timeout=10_000
                    )
                except PlaywrightTimeoutError:
                    final_host = (urlparse(page.url).hostname or "").lower()
                    return emit(
                        "SSO_RETURN_NOT_CONFIRMED",
                        f"The menu marker appeared, but EasyTrader did not return with its broker clock (host={final_host}).",
                        11,
                    )

                final_host = (urlparse(page.url).hostname or "").lower()
                if final_host != "d.easytrader.ir":
                    return emit(
                        "TRADING_APP_HOST_UNCONFIRMED",
                        f"The menu and clock appeared, but the final host was {final_host}.",
                        12,
                    )

                return emit(
                    "UI_LOGIN_CONFIRMED",
                    "EasyTrader main menu and broker clock are visible after reloading the trading app. No API was used and no order was placed.",
                    0,
                )
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        # Never print exception details: they may contain private URLs or data.
        return emit(
            "UI_PROBE_ERROR",
            f"Browser diagnostic failed ({type(exc).__name__}); no order was placed.",
            13,
        )


if __name__ == "__main__":
    sys.exit(main())
