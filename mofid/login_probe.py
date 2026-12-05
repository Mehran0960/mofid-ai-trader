"""One-shot, read-only Mofid login diagnostic.

No trading endpoints are called. No cookies, tokens, screenshots, page HTML,
or credentials are persisted or printed.
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

LOGIN_URL = "https://login.emofid.com/Login"
ALLOWED_HOSTS = {
    "login.emofid.com",
    "easytrader.emofid.com",
    "d.easytrader.ir",
    "easytrader.ir",
    "mobile.emofid.com",
    "onlineplus.mofidonline.com",
}
OTP_MARKERS = (
    "کد تایید",
    "کد تأیید",
    "کد یکبار مصرف",
    "کد یک‌بار مصرف",
    "رمز یکبار مصرف",
    "رمز یک‌بارمصرف",
    "کد پیامک",
    "one-time code",
    "verification code",
)
CHALLENGE_MARKERS = (
    "verify you are human",
    "checking your browser",
    "captcha",
    "تأیید امنیتی",
    "تایید امنیتی",
)


def emit(result: str, message: str, exit_code: int) -> int:
    # Keep output intentionally small: never print page text, URLs with query
    # parameters, entered values, cookies, or response bodies.
    print(f"RESULT={result}")
    print(f"DETAIL={message}")
    return exit_code


def locator_is_visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        return emit(
            "MISSING_SECRET",
            "The workflow did not receive both required repository secrets.",
            2,
        )

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    service_workers="block",
                )
                page = context.new_page()
                page.set_default_timeout(8_000)

                try:
                    page.goto(
                        LOGIN_URL,
                        wait_until="domcontentloaded",
                        timeout=30_000,
                    )
                    page.wait_for_timeout(1_000)
                except PlaywrightTimeoutError:
                    return emit(
                        "LOGIN_PAGE_TIMEOUT",
                        "The official login page did not finish loading.",
                        3,
                    )

                initial_host = (urlparse(page.url).hostname or "").lower()
                if initial_host not in ALLOWED_HOSTS:
                    return emit(
                        "UNEXPECTED_DOMAIN",
                        "The browser was redirected to a domain outside the allowlist; no credentials were submitted.",
                        4,
                    )

                body_text = ""
                try:
                    body_text = (page.locator("body").inner_text(timeout=2_000) or "").lower()
                except Exception:
                    pass

                captcha_selector = (
                    'iframe[src*="captcha" i], '
                    '[id*="captcha" i], '
                    '[class*="captcha" i], '
                    'input[name*="captcha" i]'
                )
                if locator_is_visible(page.locator(captcha_selector)) or any(
                    marker in body_text for marker in CHALLENGE_MARKERS
                ):
                    return emit(
                        "CHALLENGE_REQUIRED",
                        "A bot/security challenge was detected. The probe stopped without attempting to bypass it.",
                        5,
                    )

                password_box = page.locator('input[type="password"]:visible').first
                username_boxes = page.locator(
                    'input[type="text"]:visible, input[type="tel"]:visible, input:not([type]):visible'
                )

                if not locator_is_visible(password_box) or username_boxes.count() == 0:
                    return emit(
                        "LOGIN_FORM_NOT_FOUND",
                        "The expected username/password form was not found; no credentials were submitted.",
                        6,
                    )

                username_box = username_boxes.first
                # One attempt only. Never retry a rejected password.
                username_box.fill(username)
                password_box.fill(password)

                submit = page.get_by_role(
                    "button", name=re.compile(r"ورود|login", re.IGNORECASE)
                )
                if not locator_is_visible(submit):
                    submit = page.locator('button[type="submit"]:visible')
                if not locator_is_visible(submit):
                    return emit(
                        "SUBMIT_CONTROL_NOT_FOUND",
                        "The login submit control could not be identified; no form was submitted.",
                        7,
                    )

                submit.first.click()
                try:
                    page.wait_for_timeout(7_000)
                except Exception:
                    pass

                final_host = (urlparse(page.url).hostname or "").lower()
                if final_host not in ALLOWED_HOSTS:
                    return emit(
                        "UNEXPECTED_REDIRECT",
                        "After submission, the browser reached a domain outside the allowlist.",
                        8,
                    )

                final_text = ""
                try:
                    final_text = (page.locator("body").inner_text(timeout=2_000) or "").lower()
                except Exception:
                    pass

                otp_box = page.locator(
                    'input[autocomplete="one-time-code"]:visible, '
                    'input[name*="otp" i]:visible, '
                    'input[name*="code" i]:visible'
                )
                if locator_is_visible(otp_box) or any(
                    marker in final_text for marker in OTP_MARKERS
                ):
                    return emit(
                        "OTP_REQUIRED",
                        "The broker requested an additional verification code. The probe stopped; no code was requested or stored.",
                        9,
                    )

                still_on_login = (
                    final_host == "login.emofid.com"
                    and locator_is_visible(page.locator('input[type="password"]:visible'))
                )
                if still_on_login:
                    return emit(
                        "LOGIN_NOT_CONFIRMED",
                        "The login form is still visible. The probe did not retry; check the account and broker-side message manually.",
                        10,
                    )

                if final_host in {
                    "easytrader.emofid.com",
                    "d.easytrader.ir",
                    "easytrader.ir",
                    "mobile.emofid.com",
                    "onlineplus.mofidonline.com",
                }:
                    return emit(
                        "LOGIN_REDIRECTED",
                        "The browser reached an allowlisted Mofid trading application. This confirms navigation only, not account permissions or trading readiness.",
                        0,
                    )

                return emit(
                    "LOGIN_STATE_UNCLEAR",
                    "The final page did not match a known authenticated application state.",
                    11,
                )
            finally:
                # Close the ephemeral browser context; do not persist auth state.
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        # Exception messages can contain URLs or page details, so log only the type.
        return emit(
            "PROBE_ERROR",
            f"Browser diagnostic failed ({type(exc).__name__}); no order was placed.",
            12,
        )


if __name__ == "__main__":
    sys.exit(main())
